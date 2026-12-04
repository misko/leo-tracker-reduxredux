"""Publish marker-selected layout candidates without assigning a spacecraft or coordinate word."""

import json
from collections import Counter

from tools.rooftop_burst_replay.channel_reference import FRACTIONAL_APERTURE
from tools.rooftop_burst_replay.layout_evidence import ARMS, LENGTHS


def with_overlap(row, competing_events):
    """Veto only the conditional layout when another source touches a measured aperture."""
    if row.get("sample_index") is None or not row.get("placements"):
        return row
    width = FRACTIONAL_APERTURE[1] - FRACTIONAL_APERTURE[0]
    if not isinstance(competing_events, (tuple, list)):
        competing_events = tuple(competing_events)
    offsets = [0, *row["control_offsets_samples"]]
    arms = ("target_and_following", "displaced_342us", "displaced_620us")
    overlaps = [
        dict(placement=arm, source=other, slot=slot, start_sample=start, cfo_hz=cfo)
        for arm, offset in zip(arms, offsets, strict=False)
        for start, cfo, other, slot in competing_events
        if abs(row["sample_index"] + offset - start) <= width
    ]
    if not overlaps:
        return row
    return dict(
        row,
        status="clock_overlap",
        unvetoed_status=row["status"],
        directory_bytes=None,
        fields={},
        overlaps=overlaps,
    )


def clean_apertures(rows, competing_events):
    """Select strict rows whose target/following and both measured controls are uncontaminated."""
    return [
        row
        for row in rows
        if with_overlap({**row, "placements": True, "status": "measured"}, competing_events)[
            "status"
        ]
        != "clock_overlap"
    ]


def accepted_events(tracks):
    return [
        (target["sample_index"], target["cfo_hz"], n, row["slot"])
        for n, tr in enumerate(tracks, 1)
        for row in tr["slots"]
        if (target := row.get("target")) and target.get("accepted")
    ]


def clock_rows(track, observed, tiers):
    shifts = dict(zip(map(int, observed["slot"]), observed.get("displacements", ()), strict=True))
    results = observed.get("layout_results", {})
    rows = []
    for index, (slot, tier) in enumerate(zip(track["slots"], tiers, strict=True)):
        target = slot.get("target") or {}
        row = dict(
            event="clock_slot",
            slot=index,
            tier=tier,
            sample_index=target.get("sample_index"),
            cfo_hz=target.get("cfo_hz"),
            control_offsets_samples=[int(x) for x in shifts.get(index, ())],
        )
        row.update(
            results.get(index)
            or dict(
                status="not_measured" if target else "no_timing",
                directory_bytes=None,
                placements={},
                fields={},
            )
        )
        rows.append(row)
    return rows


def direct_rows(direct, results):
    rows = []
    for i, event in enumerate(direct.get("events", ())):
        key = event["sample_index"], event["cfo_hz"]
        row = dict(
            event="direct_seed",
            event_index=i,
            tier=event["status"],
            sample_index=key[0],
            cfo_hz=key[1],
            strict_matches=event.get("strict_match", []),
            expanded_matches=event.get("expanded_matches", []),
            control_offsets_samples=[],
        )
        # A duplicate may have exactly the same time/CFO as its measured neighbor.
        payload = event.get("payload")
        measured = results.get(key) if payload is not None else None
        row.update(
            measured
            or dict(
                status=(payload or {}).get("status", "not_measured"),
                directory_bytes=None,
                placements={},
                fields={},
            )
        )
        rows.append(row)
    return rows


def publish(path, source, channel, rows, *, clock=None, origin):
    statuses = Counter(r["status"] for r in rows)
    candidates = Counter(
        str(r["directory_bytes"]) for r in rows if r["status"] == "marker_candidate"
    )
    summary = dict(
        artifact=path.name,
        rows=len(rows),
        measured_rows=sum(bool(r["placements"]) for r in rows),
        matched_control_rows=sum("displaced_620us" in r["placements"] for r in rows),
        marker_candidate_rows=statuses["marker_candidate"],
        candidate_lengths=dict(candidates),
        status_counts=dict(statuses),
        control_confirmed_rows={
            name: sum(bool(r["placements"].get(name, {}).get("confirmed_lengths")) for r in rows)
            for name in ARMS[1:]
        },
    )
    document = dict(
        schema="leo.rooftop-layout-evidence/v1",
        manifest_sha256=source["manifest_sha256"],
        center_hz=source["center_hz"],
        sample_rate_hz=source["sample_rate_hz"],
        iq_sha256=source.get("iq_sha256"),
        channel=channel,
        clock=clock,
        origin=origin,
        lengths_bytes=list(LENGTHS),
        placements=list(ARMS),
        summary=summary,
        frames=rows,
        marker_counts_order=[
            "discovery_observed",
            "discovery_correct",
            "confirmation_observed",
            "confirmation_correct",
        ],
        field_bit_order="LSB first, positive soft sign favors zero",
    )
    path.write_text(json.dumps(document, allow_nan=False, separators=(",", ":")) + "\n")
    return summary
