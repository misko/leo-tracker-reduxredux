"""Opt-in FULLSAMP07 draft. Fit XYZ jointly from two bounded D24 RF readers."""

import numpy as np

from . import fullsamp05_windows as windows
from . import fullsamp06_symmetric as symmetric

ALGORITHM = "FULLSAMP07"
METHOD = "symmetric-xyz-prefix-dual-bounded-v1"
INPUT_SCHEMA = "leo.fullsamp07-bounded-rf-clock/v1"
PLACEMENTS = ("target", "following_symbol", "displaced_342us", "displaced_620us")
MIDPOINT_S = 0.5
MIN_FRAMES = 24
MIN_PER_FOLD = 2
HELD_FLOOR = 0.55
# The coordinate-prefix solver uses the deployed symmetric search budget and tie order.
STEPS_M = tuple(0.0625 / 4**i for i in range(16))
_grid = np.arange(-4, 5)
_offsets = np.array(np.meshgrid(_grid, _grid)).reshape(2, -1).T
OFFSETS = np.vstack(([0, 0], _offsets[(_offsets != 0).any(axis=1)]))
BITS = np.arange(64, dtype=np.uint64)


def _observations(recording, slot, counter8, time_s, fold, primary, secondary):
    slot, counter8, time_s, fold = map(np.asarray, (slot, counter8, time_s, fold))
    if time_s.ndim != 1 or any(a.shape != time_s.shape for a in (slot, counter8, fold)):
        raise ValueError("Inconsistent physical frame roster")
    if any(a.dtype.kind not in "iu" for a in (slot, counter8, fold)):
        raise ValueError("Frame slots, counters and fold labels must be integers")
    if not np.isfinite(time_s).all() or np.any((time_s < 0) | (time_s >= 1)):
        raise ValueError("Frame falls outside the one-second science interval")
    ticks = np.rint(time_s * 480_000_000).astype(np.int64)
    if len(ticks) and (
        np.any(slot[1:] <= slot[:-1])
        or np.any(ticks[1:] <= ticks[:-1])
        or not np.array_equal(time_s, ticks / 480_000_000)
        or (int(counter8[0]) - int(ticks[0])) % 8
        or np.any(counter8[1:] <= counter8[:-1])
        or not np.array_equal(counter8 - counter8[0], ticks - ticks[0])
    ):
        raise ValueError("Frame counters and times do not share one science counter origin")
    if not np.array_equal(fold, windows.receiver_folds(recording, ticks)):
        raise ValueError("Expected the physical receiver's random frame folds")
    primary, secondary = (np.asarray(reader, dtype=np.float32) for reader in (primary, secondary))
    for reader in (primary, secondary):
        if reader.shape != (len(ticks), 4, 3, 64):
            raise ValueError("Each bounded reader must cover four placements, XYZ and 64 bits")
        if np.any(np.abs(reader[np.isfinite(reader)]) > 2.000001):
            raise ValueError("Expected bounded RF scores in [-2, 2]")
    clean = np.isfinite(primary).all(axis=(1, 2, 3)) & np.isfinite(secondary).all(axis=(1, 2, 3))
    return slot, counter8, time_s, fold.astype(int), primary, secondary, clean


def _states(time_s, fold, primary, secondary, clean):
    states = np.full((4, 3, 3), np.nan)
    counts = np.bincount(fold[clean], minlength=4)
    if clean.sum() < MIN_FRAMES or counts.min() < MIN_PER_FOLD:
        return states
    for held in range(4):
        train = clean & (fold != held)
        measured = np.clip((primary[train, 0] + secondary[train, 0]) * 0.5, -1, 1)
        state = symmetric.fit(time_s[train] - MIDPOINT_S, measured, OFFSETS, STEPS_M)
        if state is not None:
            states[held] = state
    return states


def fit_clock(recording, slot, counter8, time_s, fold, primary, secondary):
    """Return four held-fold midpoint states [fold, (p, v, a), XYZ], NaN on abstention."""
    _, _, time_s, fold, primary, secondary, clean = _observations(
        recording, slot, counter8, time_s, fold, primary, secondary
    )
    return _states(time_s, fold, primary, secondary, clean)


def analyze_clock(recording, clock, slot, counter8, time_s, fold, primary, secondary):
    """Return the physical random-held predictions and identical per-axis RF checks."""
    slot, counter8, time_s, fold, primary, secondary, clean = _observations(
        recording, slot, counter8, time_s, fold, primary, secondary
    )
    states = _states(time_s, fold, primary, secondary, clean)
    return _grade_states(recording, clock, slot, counter8, time_s, fold, primary, secondary, clean, states)


def _grade_states(recording, clock, slot, counter8, time_s, fold, primary, secondary, clean, states):
    """Grade only outer-held rows for each supplied fold state on both bounded readers."""
    fitted = np.isfinite(states).all(axis=(1, 2))
    held = np.flatnonzero(clean & fitted[fold])
    dt = (time_s[held] - MIDPOINT_S)[:, None]
    p, v, a = np.moveaxis(states[fold[held]], 1, 0)
    xyz = p + dt * v + 0.5 * dt * dt * a
    words = np.ascontiguousarray(xyz, dtype="<f8").view("<u8")
    forecast = ((words[..., None] >> BITS) & 1).astype(bool)
    left, right = primary[held], secondary[held]
    qualified = (
        ((left < 0) == (right < 0)) & (np.abs(left) >= HELD_FLOOR) & (np.abs(right) >= HELD_FLOOR)
    )
    matched = qualified & ((left < 0) == forecast[:, None])
    per_fold = []
    sufficient = clean.sum() >= MIN_FRAMES and np.bincount(fold[clean], minlength=4).min() >= MIN_PER_FOLD
    for k, state in enumerate(states):
        row = dict(
            held_fold=k, held_frames=int((clean & (fold == k)).sum()),
            train_frames=int((clean & (fold != k)).sum()),
        )
        if fitted[k]:
            row.update(status="fit", position_m=state[0].tolist(), velocity_mps=state[1].tolist(),
                       acceleration_mps2=state[2].tolist())
        else:
            row["status"] = "no_symmetric_fit" if sufficient else "insufficient_clean_frames"
        per_fold.append(row)
    return dict(
        schema="leo.rooftop-fullsamp07-draft-clock/v1", algorithm_name=ALGORITHM, method=METHOD,
        recording=recording, clock=int(clock), layout_bytes=24, midpoint_s=MIDPOINT_S,
        frame_fold_seed=windows.FOLD_SEED, placements=list(PLACEMENTS), axes=list("XYZ"),
        bit_order="LSB 0 to MSB 63", held_floor=HELD_FLOOR, native_frames=len(fold),
        clean_frames=int(clean.sum()), predicted_frames=len(held), fold=fold.tolist(),
        slot=slot.tolist(), counter8=counter8.tolist(), time_s=time_s.tolist(), per_fold=per_fold,
        held_rows=held.tolist(), xyz_m=xyz.tolist(), qualified_counts=qualified.sum(0).tolist(),
        matched_counts=matched.sum(0).tolist(),
    )
