"""Original-first attribution on the physical random held frames of one clock."""

import numpy as np

from . import fullsamp06_symmetric as symmetric


def _hex_masks(masks):
    # Explicit little-endian lanes preserve bit index 63 without a JS integer conversion.
    words = np.packbits(masks, axis=-1, bitorder="little").view("<u8").reshape(-1, 3)
    return [[format(int(value), "016x") for value in row] for row in words]


def select(original, time, fold, soft, bounded_secondary, offsets, steps):
    clean = np.isfinite(soft).all(axis=(1, 2, 3, 4))
    target = None
    if bounded_secondary is not None:
        bounded = np.asarray(bounded_secondary, dtype=np.float32)
        if bounded.shape == (len(time), 4, 3, 64):
            bounded = bounded[:, 0]
        if bounded.shape != (len(time), 3, 64):
            raise ValueError("Expected one bounded SSS-17 XYZ target per native frame")
        legacy = soft[:, 1, 0]
        finite = np.isfinite(legacy)
        if not (
            np.array_equal(np.isfinite(bounded), finite)
            and np.array_equal(np.signbit(bounded[finite]), np.signbit(legacy[finite]))
            and np.array_equal(bounded[:, 2], legacy[:, 2], equal_nan=True)
        ):
            raise ValueError("Bounded SSS-17 and original reader disagree on frame measurements")
        primary = soft[:, 0, 0]
        target = np.clip(np.stack([primary, bounded], axis=1).mean(axis=1, dtype=np.float32), -1, 1)

    xyz = np.full((len(time), 3), np.nan)
    source = np.full(len(time), "unavailable", dtype="U18")
    original_rows = np.asarray(original["held_rows"], dtype=int)
    xyz[original_rows] = np.asarray(original["candidate_xyz_m"]).reshape(-1, 3)
    source[original_rows] = "original"
    fold_states = []
    for row in original["states"]:
        held = row["held_fold"]
        test = clean & (fold == held)
        entry = dict(
            held_fold=held, source="unavailable", reason=row["status"], held_frames=int(test.sum())
        )
        fold_states.append(entry)
        if row["status"] == "paired":
            entry.update(
                source="original",
                reason="original_fit",
                position_m=row["candidate_position_m"],
                velocity_mps=row["candidate_velocity_mps"],
                acceleration_mps2=row["candidate_acceleration_mps2"],
            )
            continue
        if row["status"] != "no_paired_seed":
            continue
        if target is None:
            entry["reason"] = "bounded_secondary_unavailable"
            continue
        train = clean & (fold != held)
        state = symmetric.fit(time[train] - 0.5, target[train], offsets, steps)
        if state is None:
            entry["reason"] = "no_symmetric_fit"
            continue
        p, v, a = state
        t = (time[test] - 0.5)[:, None]
        xyz[test] = p + t * v + 0.5 * t * t * a
        source[test] = "symmetric_fallback"
        entry.update(
            source="symmetric_fallback",
            reason="original_missing",
            position_m=p.tolist(),
            velocity_mps=v.tolist(),
            acceleration_mps2=a.tolist(),
        )

    fallback = np.flatnonzero(source == "symmetric_fallback")
    forecast = np.ascontiguousarray(xyz[fallback], dtype="<f8").view("<u8")
    prediction = ((forecast[..., None] >> np.arange(64, dtype="u8")) & 1).astype(bool)
    measured = soft[fallback]
    signs = measured[:, 0] < 0
    qualified = (signs == (measured[:, 1] < 0)) & (np.abs(measured).min(axis=1) >= 0.55)
    matched = qualified & (prediction[:, None] == signs)
    held_rows = np.flatnonzero(source != "unavailable")
    return dict(
        per_fold=fold_states,
        row_source=source.tolist(),
        held_rows=held_rows.tolist(),
        xyz_m=xyz[held_rows].tolist(),
        original_frames=len(original_rows),
        fallback_frames=len(fallback),
        unavailable_frames=len(time) - len(held_rows),
        fallback_rows=fallback.tolist(),
        fallback_target_qualified_hex=_hex_masks(qualified[:, 0]),
        fallback_target_matched_hex=_hex_masks(matched[:, 0]),
        fallback_qualified_counts=qualified.sum(axis=0).tolist(),
        fallback_matched_counts=matched.sum(axis=0).tolist(),
    )
