"""Decode each window with the channel-relative field assignments and controls used in replay."""

import csv
import json
import sys

import numpy as np

from tools.export_rooftop_x_bits import matched_ranks, xyz
from tools.rooftop_burst_replay import channel_reference as channel
from tools.rooftop_burst_replay import random_id, stable_x
from tools.rooftop_burst_replay.field_soft import field_soft
from tools.rooftop_burst_replay.payload import HALF_WIDTH, REPORTS, fields

sys.path[:0] = [
    str(REPORTS / "2026_11_29_rooftop_x_recovery"),
    str(REPORTS / "2026_11_29_rooftop_motion_fit"),
]
import fit  # noqa: E402
import frame_heatmap  # noqa: E402

LABELS = [f"ID{b}" for b in reversed(range(16))] + [f"X{b}" for b in reversed(range(64))]


def reconcile_ids(results):
    """Require a full 16-bit gated read and consistent partial reads."""
    short = {r["low15"] for r in results.values() if r.get("low15") is not None}
    full = {r["low16"] for r in results.values() if r.get("low16") is not None}
    if len(short) > 1 or len(full) > 1 or any((word & 0x7FFF) not in short for word in full):
        return dict(status="conflicting_reads", low15=None, low16=None)
    return dict(
        status="accepted" if full else "low15_only" if short else "abstain",
        low15=next(iter(short), None),
        low16=next(iter(full), None),
    )


def number_decision(narrow, track, *, burst, track_number):
    results = {}
    for label, key in (("integer_seeds", "seed"), ("fractional_starts", "target")):
        slots = [s for s in track["slots"] if s[key] and (key == "seed" or s[key]["accepted"])]
        results[label] = random_id.evaluate(
            narrow,
            [s[key]["sample_index"] for s in slots],
            [s[key]["cfo_hz"] for s in slots],
            [s["slot"] for s in slots],
            burst,
            track_number,
        )
    return {**reconcile_ids(results), "reads": results}


def read_track(reader, track, rate):
    slots = track["slots"]
    length = len(slots)
    if [r["slot"] for r in slots] != list(range(length)) or not length:
        raise ValueError("expected a contiguous nonempty frame opportunity grid")
    targets = [r["target"] if r["target"] and r["target"]["accepted"] else None for r in slots]
    active = np.array([r is not None for r in targets])
    starts = np.array([r["sample_index"] for r in targets if r], dtype=float)
    cfos = np.array([r["cfo_hz"] for r in targets if r], dtype=float)
    size = len(reader.samples)
    lo, hi = int(fields.T.min()) - HALF_WIDTH, int(fields.T.max()) + HALF_WIDTH
    plan = xyz.soft.window_plan(starts, size, rate, num_blocks=1, aperture=(lo, hi))
    clean = xyz.clean_apertures(plan, reader.rails)
    clean_targets = xyz.clean_apertures({s: (0, ()) for s in starts}, reader.rails)
    shared = np.array([s in clean for s in starts], dtype=bool)
    shifts = [clean[s][1] for s in starts[shared]]
    evidence, y_phase = stable_x.measure_xy_evidence(reader, starts[shared], cfos[shared], shifts)
    eligible = np.zeros(length, dtype=bool)
    eligible[active] = shared
    clipped = np.zeros(length, dtype=bool)
    clipped[active] = [s not in clean_targets for s in starts]
    signed = np.full((length, 80), np.nan)
    joint_x = np.full((length, 64), np.nan)
    ranks = np.zeros((length, 64), dtype=int)
    words = []
    direct_records = []
    markers = np.zeros(length, dtype=bool)
    phases = np.zeros(length, dtype=bool)
    tested = np.zeros(length, dtype=bool)
    times = np.array([s["predicted_sample"] for s in slots], dtype=float) / rate
    times[active] = starts / rate
    for slot, s, f in zip(np.flatnonzero(active), starts, cfos, strict=True):
        if s + lo < 0 or s + hi >= size:
            continue
        bands = reader.arc.covered(fields.DATA, f)
        p = channel.products(reader.samples, s, f, reader.arc, mode="sss-17")
        measured = field_soft(p[0], bands)
        signed[slot] = np.r_[measured["id"][::-1], measured["x"][::-1]]
        if s + channel.FRACTIONAL_APERTURE[0] < 0 or s + channel.FRACTIONAL_APERTURE[1] >= size:
            continue
        joint = channel.products(reader.samples, s, f, reader.arc)
        x = field_soft(joint[0], bands)["x"]
        joint_x[slot] = x[::-1]
        tested[slot] = True
        ranks[slot] = matched_ranks(joint, np.isfinite(x))[::-1]
        layouts = fields.all_layouts(joint, bands)
        if not clipped[slot]:
            for record in layouts:
                if record["layout_supported"]:
                    direct_records.append(
                        dict(
                            slot=int(slot),
                            directory_bytes=record["directory_bytes"],
                            marker=record["marker"],
                            axes={
                                axis: {
                                    k: row[k]
                                    for k in (
                                        "mask",
                                        "raw_word",
                                        "read_bits",
                                        "conditional_axis_quality",
                                        "phase_projection",
                                        "wrong_symbol_phase_projection",
                                    )
                                }
                                for axis, row in record["axes"].items()
                            },
                        )
                    )
        layout = next(r for r in layouts if r["directory_bytes"] == 24)
        markers[slot] = layout["layout_supported"]
        axis = layout["axes"].get("X")
        if axis is not None:
            phases[slot] = axis["conditional_axis_quality"]
            if markers[slot] and phases[slot] and not clipped[slot] and np.isfinite(x).all():
                words.append(dict(slot=int(slot), x_hex=axis["raw_word"]))
    return dict(
        active=active,
        eligible=eligible,
        control_shifts=np.asarray(shifts, dtype=int).reshape(-1, 2),
        clipped=clipped,
        times=times,
        signed=signed,
        ranks=ranks,
        evidence=evidence,
        xy_evidence=np.stack((evidence[:, stable_x.METHODS.index("17_unit")], y_phase), axis=1),
        words=words,
        direct_records=direct_records,
        markers=markers,
        phases=phases,
        tested=tested,
        joint_x=joint_x,
    )


def held_consensus(signed, slots, folds):
    """Predict each frame's signs from measured frames in the other random groups."""
    reference = np.full_like(signed, np.nan)
    for fold in np.unique(folds):
        held = folds == fold
        votes = np.nansum(signed[slots[~held]], axis=0)
        reference[slots[held]] = np.where(votes == 0, np.nan, np.sign(votes))
    return reference


def write_csv(path, track, data):
    columns = [
        "slot",
        "time_ms",
        "accepted",
        "eligible",
        "clipped",
        "cfo_hz",
        "marker_passed",
        "x_phase_passed",
        *LABELS,
        *(f"joint_{n}" for n in LABELS[16:]),
        *(f"joint_rank_{n}" for n in LABELS[16:]),
    ]
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(columns)
        for k, s in enumerate(track["slots"]):
            target = s["target"]
            writer.writerow(
                [
                    k,
                    data["times"][k] * 1000 if np.isfinite(data["times"][k]) else "",
                    data["active"][k],
                    data["eligible"][k],
                    data["clipped"][k],
                    target["cfo_hz"] if target else "",
                    data["markers"][k] if data["tested"][k] else "",
                    data["phases"][k] if data["tested"][k] else "",
                    *(format(v, ".12g") if np.isfinite(v) else "" for v in data["signed"][k]),
                    *(format(v, ".12g") if np.isfinite(v) else "" for v in data["joint_x"][k]),
                    *(rank or "" for rank in data["ranks"][k]),
                ]
            )


def track_products(directory, number, track, data, ident, *, xy_motion):
    """Keep each original slot in the raw, repeated-bit and motion-aware plots."""
    from tools.rooftop_burst_replay.xy_motion import frame_folds

    stem = f"clock-{number:02d}"
    title = f"Clock {number} · 17-carrier SSS"

    def make(suffix):
        return directory / f"{stem}-{suffix}"

    mask = data["eligible"]
    active = data["active"]
    signed = data["signed"]
    slots = np.flatnonzero(mask)
    seed = xy_motion["seeds"][0]
    folds = frame_folds(xy_motion["burst"], number, slots, seed)
    static = held_consensus(signed, slots, folds)
    frame_heatmap.render(make("bits.png"), title, signed, active, mask, mode="bits")
    frame_heatmap.render(
        make("consistency.png"), title, signed * static, active, mask, mode="random_static"
    )
    motion = dict(
        status=xy_motion["status"],
        split_method="random_frame",
        seed=seed,
        consistency_slots=slots.tolist(),
        consistency_folds=folds.tolist(),
    )
    if xy_motion["status"] == "analyzed":
        x = xy_motion["axes"]["X"]
        fit_slots = np.asarray(xy_motion["slot"], dtype=int)
        fit_folds = np.asarray(xy_motion["folds"][0], dtype=int)
        # Fits can exclude frames where the paired X/Y aperture was incomplete.
        moving = held_consensus(signed, fit_slots, fit_folds)
        moving[fit_slots, 16:] = fit.signs(x["held_target_m"]["moving"], np.arange(63, -1, -1))
        fit_mask = np.zeros_like(mask)
        fit_mask[fit_slots] = True
        frame_heatmap.render(
            make("motion.png"), title, signed * moving, active, fit_mask, mode="random_held"
        )
        low_bit, high_bit = xy_motion["fitted_bit_range_lsb0"]
        motion.update(
            midpoint_x_m=x["midpoint_m"],
            velocity_x_mps=x["velocity_mps"],
            fit_slots=fit_slots.tolist(),
            fit_folds=fit_folds.tolist(),
            fit_bits_lsb0=list(range(low_bit, high_bit + 1)),
            xy_fit_artifact=f"{stem}-xy-motion.json",
        )
    write_csv(make("frames.csv"), track, data)
    make("fits.json").write_text(json.dumps(motion, allow_nan=False, indent=2) + "\n")
    make("id.json").write_text(json.dumps(ident, allow_nan=False, indent=2) + "\n")
    return dict(
        clock=number,
        expected_slots=len(mask),
        accepted_frames=int(active.sum()),
        eligible_frames=int(mask.sum()),
        confirmed_id=ident["low16"],
        id_decision=ident["status"],
        low15=ident["low15"],
        single_frame_x_words=data["words"],
        record_marker_passes=int(data["markers"].sum()),
        x_phase_passes=int(data["phases"].sum()),
        motion={
            k: v
            for k, v in motion.items()
            if k in ("status", "split_method", "midpoint_x_m", "velocity_x_mps")
        },
    )
