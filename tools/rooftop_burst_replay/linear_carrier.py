"""Balanced frame folds and a linear received-frequency fit to training preambles."""

import hashlib

import numpy as np

FOLD_COUNT = 4
FOLD_SEED = 20261130
METHOD = "random-frame-linear-v1"
STEP_HZ = 250
MID_OFFSETS = np.arange(-40_000, 40_001, STEP_HZ)
SLOPES = np.arange(-150_000, 150_001, 2_500)


def frame_folds(count, burst_key, clock_number):
    """Assign every nominal opportunity once, independent of its strength or detection."""
    key = f"{FOLD_SEED}:{burst_key}:{clock_number}".encode()
    seed = int.from_bytes(hashlib.sha256(key).digest()[:16], "big")
    rng = np.random.Generator(np.random.PCG64(seed))
    return rng.permutation(np.arange(count) % FOLD_COUNT)


def frequency_grid(seed_hz, half_duration_s):
    # The extra bin at both edges allows interpolation at integer grid points too.
    drift_hz = int(np.ceil(half_duration_s * SLOPES[-1] / STEP_HZ)) * STEP_HZ
    span = int(MID_OFFSETS[-1]) + drift_hz + STEP_HZ
    return seed_hz + np.arange(-span, span + 1, STEP_HZ)


def fit_line(scores, times_from_mid_s, frequencies, seed_hz, half_duration_s, limit_hz):
    """Maximize mean PSS+SSS on a line, interpolating the score between measured bins."""
    midpoints = seed_hz + MID_OFFSETS
    columns = (midpoints - frequencies[0]) // STEP_HZ
    rows = np.arange(len(times_from_mid_s))[:, None]
    best_rank = (-np.inf, -np.inf)
    best = None
    for slope in SLOPES:
        allowed = abs(midpoints) + abs(slope) * half_duration_s <= limit_hz
        if not np.any(allowed):
            continue
        fractional_bins = (times_from_mid_s * slope / STEP_HZ)[:, None]
        lower = np.floor(fractional_bins).astype(int)
        weight = fractional_bins - lower
        left = columns[allowed] + lower
        profile = (scores[rows, left] * (1 - weight) + scores[rows, left + 1] * weight).mean(0)
        k = int(np.argmax(profile))
        rank = (profile[k], -abs(slope))
        if rank > best_rank:
            best_rank = rank
            best = int(midpoints[allowed][k]), int(slope)
    if best is None:
        raise ValueError("no carrier inside the acquisition bandwidth")
    return best
