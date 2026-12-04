"""Publish each strict slot's self-contained grammar decision and conditional raw field signs."""

import json
from collections import Counter

import numpy as np

from leo.contracts.starlink_frequency import id_if_hz
from tools.rooftop_burst_replay import (
    channel_reference,
    grammar_motion,
    layout_grammar,
    layout_publication,
)
from tools.rooftop_burst_replay.layout_signature_report import render


def agreement(length, signature):
    if signature is None:
        return "grammar_only" if length not in (None, 24) else "neither_alternate"
    if length is None:
        return "signature_only"
    if length == 24:
        return "grammar_fixed24_signature_alternate"
    return "same_alternate" if length == signature else "different_alternates"


def publish(
    staging,
    rows,
    source,
    burst,
    channel,
    clock,
    others,
    arc,
    comparison,
    *,
    held_forecasts=None,
    fit=None,
):
    selected = layout_publication.clean_apertures(rows, others)
    if not selected:
        return None
    doc, frames = layout_grammar.assess(
        np.stack([r["grammar"] for r in selected]), [r["slot"] for r in selected]
    )
    counts = Counter()
    for frame, r in zip(frames, selected, strict=True):
        frame.update({k: r[k] for k in ("sample_index", "cfo_hz", "control_offsets_samples")})
        if comparison is not None:
            other = comparison.get(frame["slot"])
            frame["signature_alternate_bytes"] = other
            detail = agreement(frame["directory_bytes"], other)
            frame["comparison"] = detail
            counts[detail] += 1
    stem = f"clock-{clock:02d}-layout-grammar"
    summary = dict(
        **doc,
        artifact=stem + ".json",
        signature_comparison=dict(counts) if comparison is not None else None,
    )
    motion = grammar_motion.attach(frames, selected, held_forecasts, fit)
    if motion:
        motion["plot"] = stem + "-motion.png"
        grammar_motion.render(staging / motion["plot"], frames, clock)
        summary["changing_x"] = motion
    if doc["field_comparisons"]:
        summary["plot"] = stem + ".png"
        render(
            staging / summary["plot"],
            [r for r in frames if r["status"] == "candidate_alternate"],
            clock,
        )
    ledger = dict(
        schema="leo.rooftop-layout-grammar/v1",
        method="single-frame-odd-resource-grammar-v1",
        manifest_sha256=source["manifest_sha256"],
        iq_sha256=source["iq_sha256"],
        burst_id=burst,
        channel=channel,
        clock=clock,
        origin="strict",
        center_hz=source["center_hz"],
        requested_if_hz=id_if_hz(channel),
        sample_rate_hz=source["sample_rate_hz"],
        guarded_edges_hz=list(arc.bounds),
        demodulator=channel_reference.SELECTED_MODE,
        min_log_evidence=layout_grammar.MIN_SCORE,
        min_rival_or_null_margin=layout_grammar.MIN_MARGIN,
        score_unit=(
            "Natural log evidence relative to unbiased independent signs. Scores are uncalibrated."
        ),
        decision_rule=(
            "All eight lengths compete with the null. Any qualifying wrong placement "
            "vetoes a target nomination."
        ),
        bit_order=(
            "Hex masks use LSB 0. Held marks measured even physical DATA indices "
            "unused by all seven grammar tests."
        ),
        rooftop_witnesses_by_length=layout_grammar.WITNESSES,
        overlap_excluded=len(rows) - len(selected),
        summary=summary,
        frames=frames,
    )
    (staging / summary["artifact"]).write_text(
        json.dumps(ledger, allow_nan=False, separators=(",", ":")) + "\n"
    )
    return summary
