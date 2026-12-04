"""Infer short-window ECEF curvature from training-only X/Y RF estimates."""

import numpy as np

from tools.rooftop_burst_replay import fine_motion

EARTH_GM = 3.986004418e14
EARTH_ROTATION = 7.292115e-5
GENERIC_RADIUS_M = 6_920_000.0


def acceleration_xy(position, velocity):
    """ECEF acceleration [m/s²] from gravity, centrifugal and Coriolis terms."""
    radial = -EARTH_GM / GENERIC_RADIUS_M**3 + EARTH_ROTATION**2
    return radial * np.asarray(position) + 2 * EARTH_ROTATION * np.array(
        [velocity[1], -velocity[0]]
    )


def held_votes(
    time,
    observations,
    groups,
    lines,
    *,
    acceleration_sign=1,
    final_path_bits=(),
    target_only=False,
    return_paths=False,
    midpoint_s=0.1,
):
    """Return (axis, split, frame, placement, bit) signed vote forecasts.

    Observations have shape (frame, axis X/Y, placement, bit). Each input line
    (axis, split, held fold, placement, position/velocity) must be estimated on
    the complementary random training frames. Every physical/time control is
    fitted independently. A zero or reversed sign produces the matched linear
    or sign-reversed experimental control. Optional final_path_bits forecasts
    selected signs from the finest training winner on each fold and placement.
    For benchmark replay, target_only needs only the first physical placement.
    return_paths also returns its final (midpoint, velocity, acceleration).
    """
    time = np.asarray(time)
    observations = np.asarray(observations)
    groups = np.asarray(groups)
    lines = np.asarray(lines)
    arms = 1 if target_only else 4
    if time.ndim != 1 or observations.shape != (len(time), 2, arms, 64):
        raise ValueError("expected one timestamp and two four-placement, 64-bit axes per frame")
    if groups.ndim != 2 or groups.shape[1] != len(time) or lines.ndim != 5:
        raise ValueError("expected per-frame split labels and fold-specific X/Y lines")
    folds = lines.shape[2]
    if (
        not len(time)
        or not len(groups)
        or folds < 2
        or lines.shape != (2, len(groups), folds, 4, 2)
        or not np.issubdtype(groups.dtype, np.integer)
        or any(not np.array_equal(np.unique(labels), np.arange(folds)) for labels in groups)
    ):
        raise ValueError("missing or incompatible held folds")
    if acceleration_sign not in (-1, 0, 1):
        raise ValueError("expected physical, zero, or sign-reversed acceleration")
    if not (
        np.isfinite(lines).all() and np.isfinite(time).all() and np.isfinite(observations).all()
    ):
        raise ValueError("motion inputs must be finite")
    centered = time - midpoint_s
    result = np.empty((2, len(groups), len(time), arms, 64))
    paths = np.empty((2, len(groups), folds, 3)) if return_paths else None
    for split, labels in enumerate(groups):
        for fold in range(folds):
            held = labels == fold
            train_time, test_time = centered[~held], centered[held]
            for arm in range(arms):
                pos, vel = lines[:, split, fold, arm].T
                accel = acceleration_sign * acceleration_xy(pos, vel)
                for axis in range(2):
                    measured = observations[~held, axis, arm]
                    baseline, winner = fine_motion.neighborhood_vote(
                        pos[axis],
                        vel[axis],
                        train_time,
                        measured,
                        test_time,
                        acceleration=accel[axis],
                    )
                    save_path = return_paths and arm == 0
                    forecast = fine_motion.refine(
                        winner,
                        train_time,
                        measured,
                        test_time,
                        baseline,
                        acceleration=accel[axis],
                        final_path_bits=final_path_bits,
                        return_path=save_path,
                    )
                    if save_path:
                        forecast, line = forecast
                        paths[axis, split, fold] = (*line, accel[axis])
                    result[axis, split, held, arm] = forecast
    if return_paths:
        return result, paths
    return result
