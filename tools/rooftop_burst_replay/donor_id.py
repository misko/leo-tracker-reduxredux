"""Produce donor-independent ID evidence while one strict rooftop clock is in memory."""

import hashlib

import numpy as np

from leo.contracts.rooftop_donor import PLACEMENTS, SCHEMA, score, target_word
from tools.rooftop_burst_replay import channel_reference
from tools.rooftop_burst_replay.field_soft import field_soft
from tools.rooftop_burst_replay.payload import fields

__all__ = ["collect", "score", "target_word"]


def collect(reader, tracks, data, *, burst, clock, channel: int, manifest_sha256, iq_sha256=None):
    """Summarize the 4×16 SSS-17 means on two random whole-frame halves.

    tracks is the list of independently acquired strict clocks. data is the
    existing minute_fields.read_track output for the one-based clock. Reuse
    its passband/rail-qualified, disjoint control placements. Divide *all*
    eligible slots randomly before applying any shared placement exclusions.
    """
    if type(clock) is not int or not 1 <= clock <= len(tracks):
        raise ValueError("expected the one-based index of a strict clock")
    track = tracks[clock - 1]
    eligible = np.flatnonzero(data["eligible"])
    shifts = np.asarray(data["control_shifts"])
    if len(data["eligible"]) != len(track["slots"]) or shifts.shape != (len(eligible), 2):
        raise ValueError("each eligible slot needs two matched displacements")
    seed = hashlib.sha256(f"split-v1/{burst}/{clock}".encode()).hexdigest()[:16]
    halves = np.empty(len(eligible), dtype=np.int8)
    for k, ix in enumerate(
        np.array_split(np.random.default_rng(int(seed, 16)).permutation(len(eligible)), 2)
    ):
        halves[ix] = k
    other = np.sort(
        [
            slot["target"]["sample_index"]
            for i, t in enumerate(tracks, 1)
            if i != clock
            for slot in t["slots"]
            if slot["target"] and slot["target"]["accepted"]
        ]
    )
    # The measured support spans SSS, nominal data and the following symbol.
    lo = int(fields.T.min()) - channel_reference.HALF_WIDTH
    hi = int(fields.T.max()) + channel_reference.HALF_WIDTH
    totals = np.zeros((2, 4, 16))
    kept = [[], []]
    excluded = dict(aperture=0, other_clock_overlap=0, incomplete_carriers=0)
    for index, slot in enumerate(eligible):
        event = track["slots"][slot]["target"]
        if not event or not event["accepted"]:
            raise ValueError("eligible donor row does not carry a strict frame")
        if np.isnan(shifts[index]).all():
            excluded["missing_control_plan"] = excluded.get("missing_control_plan", 0) + 1
            continue
        if not np.isfinite(shifts[index]).all():
            raise ValueError("incomplete matched displacement pair")
        pos = event["sample_index"] + np.r_[0, shifts[index]]
        if (
            np.any(pos + lo < 0)
            or np.any(pos + hi >= len(reader.samples))
            or np.any(
                np.searchsorted(reader.rails, np.ceil(pos + lo))
                != np.searchsorted(reader.rails, np.floor(pos + hi), side="right")
            )
        ):
            excluded["aperture"] += 1
            continue
        if np.any(
            np.searchsorted(other, pos - (hi - lo))
            != np.searchsorted(other, pos + (hi - lo), side="right")
        ):
            excluded["other_clock_overlap"] += 1
            continue
        measured = _read(reader, pos, event["cfo_hz"])
        if not np.isfinite(measured).all():
            excluded["incomplete_carriers"] += 1
            continue
        half = halves[index]
        totals[half] += measured
        kept[half].append(int(slot))
    return dict(
        schema=SCHEMA,
        burst=burst,
        clock=clock,
        channel=channel,
        manifest_sha256=manifest_sha256,
        iq_sha256=list(iq_sha256) if iq_sha256 is not None else None,
        placements=list(PLACEMENTS),
        bit_order="lsb_first",
        phase_estimator="sss-17",
        split_seed_hex=seed,
        eligible_frames=len(eligible),
        half_slots=kept,
        half_counts=list(map(len, kept)),
        excluded=excluded,
        half_signs=[
            (total / len(slots)).tolist() if slots else [[None] * 16 for _ in PLACEMENTS]
            for total, slots in zip(totals, kept, strict=True)
        ],
    )


def _read(reader, pos, cfo):
    products = [
        channel_reference.products(reader.samples, p, cfo, reader.arc, mode="sss-17") for p in pos
    ]
    measured = np.stack((*products[0], products[1][0], products[2][0]))
    return field_soft(measured, reader.arc.covered(fields.DATA, cfo))["id"]
