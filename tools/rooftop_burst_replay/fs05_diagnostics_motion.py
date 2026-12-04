"""Experimental FS04 moving-bit pair test on four random receiver-time folds."""

import numpy as np
from scipy.optimize import linear_sum_assignment

from . import curved_motion, fullsamp03_motion, motion_candidate, velocity_prior

# Frozen FS04 moving-bit roster, in binary64 LSB-first numbering.
SITES = (
    (21, 22, 23, *range(26, 45)),
    (21, 22, *range(25, 43)),
    (30, 36, 37, 39, 40),
)
METRICS = ("pairs", "both_strong", "both_agree", "both_reversed", "baseline_veto", "new_readings")


class _ZSearch(velocity_prior.Search):
    """FS04's Z search has a flat prior inside the shared velocity bounds."""

    def __init__(self, time, observations):
        self.t = np.ascontiguousarray(time, dtype="f8")
        self.obs = np.clip(observations, -1, 1)
        self.prior_v = np.asarray([-velocity_prior.VMAX, velocity_prior.VMAX])
        self.prior_logp = np.zeros(2)
        self.tables = {}


def _staged_z(position, speed, acceleration, time, measured, held):
    state = np.array([position, speed, acceleration], dtype="f8")
    t = np.ascontiguousarray(time[~held], dtype="f8")
    y = np.ascontiguousarray(np.clip(measured[~held], -1, 1), dtype="f8")
    widths = np.spacing(abs(position)) * 2.0 ** np.arange(52)
    for power in range(2, -30, -2):
        step = 2.0**power
        sites = np.flatnonzero((widths >= 4 * step) & (widths <= 64 * step))
        if len(sites):
            velocity_prior.native().fit_acceleration_grid(
                t, y, len(t), int(sites[0]), int(sites[-1]), 0.5, step, acceleration, state
            )
    t = time[held]
    return velocity_prior.signs(state[0] + (state[1] * t + 0.5 * state[2] * t**2))


def held_forecast(time, folds, primary):
    """Refit independently on each placement. Omit the selected fold at every stage."""
    centered = np.ascontiguousarray(time - 0.5)
    xy, _ = motion_candidate.fit_geometry(
        time, primary[:, :, :2].swapaxes(1, 2), folds[None].astype("i4"), None, midpoint_s=0.5
    )
    search = _ZSearch(centered, primary[:, :, 2])
    result = np.zeros(primary.shape, dtype="i1")
    for fold in range(4):
        held = folds == fold
        train_time = np.ascontiguousarray(centered[~held])
        for arm in range(4):
            pos, speed = xy[:, 0, fold, arm].T
            acceleration = curved_motion.acceleration_xy(pos, speed)
            for axis in range(2):
                signs, _ = fullsamp03_motion.staged_forecast(
                    pos[axis],
                    speed[axis],
                    acceleration[axis],
                    axis,
                    train_time,
                    np.ascontiguousarray(primary[~held, arm, axis]),
                    centered[held],
                    0.5,
                )
                result[held, arm, axis] = np.sign(signs)
            seed = velocity_prior.anchors(search.obs[~held, arm].mean(axis=0))[0]
            z, vz = search.fit(held, arm, np.ptp(train_time), (seed, 0.0))[0]
            az = -curved_motion.EARTH_GM * z / curved_motion.GENERIC_RADIUS_M**3
            result[held, arm, 2] = _staged_z(z, vz, az, centered, primary[:, arm, 2], held)
    return result


def phase_pairs(slot, eligible, negative):
    """Disjoint opposite signs in the same broadcast phase, minimizing slot separation."""
    pairs = []
    for phase in np.unique(slot[eligible] % 25):
        use = eligible & (slot % 25 == phase)
        low, high = np.flatnonzero(use & ~negative), np.flatnonzero(use & negative)
        if len(low) and len(high):
            i, j = linear_sum_assignment(np.abs(slot[low, None] - slot[high]))
            pairs.extend(zip(low[i], high[j], strict=True))
    return np.asarray(pairs, dtype=int).reshape(-1, 2)


def score(slot, folds, prediction, soft, masks, ones):
    """Count signed held pairs and vacant reference sites, with equal budgets on all arms."""
    stats = np.zeros((4, 3, 64, len(METRICS)), dtype=int)
    for axis, sites in enumerate(SITES):
        for bit in sites:
            evidence = soft[:, :, :, axis, bit]
            valid = np.isfinite(evidence).all((1, 2)) & (evidence != 0).all((1, 2))
            flag = np.uint64(1) << np.uint64(bit)
            occupied, negative = (masks[:, axis] & flag) != 0, (ones[:, axis] & flag) != 0
            for arm in range(4):
                forecast = prediction[:, arm, axis, bit]
                for fold in range(4):
                    pairs = phase_pairs(
                        slot, valid & (folds == fold) & (forecast != 0), forecast < 0
                    )
                    if not len(pairs):
                        continue
                    rf = evidence[pairs, :, arm]
                    expected = forecast[pairs, None]
                    strong = (abs(rf) >= 0.55).all((1, 2))
                    agree = strong & (np.sign(rf) == expected).all((1, 2))
                    reverse = strong & (np.sign(rf) == -expected).all((1, 2))
                    veto = (occupied[pairs] & (negative[pairs] != (forecast[pairs] < 0))).any(1)
                    stats[arm, axis, bit] += (
                        len(pairs),
                        strong.sum(),
                        agree.sum(),
                        reverse.sum(),
                        (agree & veto).sum(),
                        (~occupied[pairs[agree & ~veto]]).sum(),
                    )
    return stats


def evaluate(soft, time, folds, slot, masks, ones, *, prediction=None):
    raw = soft.reshape(len(time), 2, 4, 3, 64)
    clean = np.isfinite(raw).all(axis=(1, 2, 3, 4))
    labels = folds[clean]
    result = dict(
        status="insufficient_clean_frames",
        clean_frames=int(clean.sum()),
        required_clean_frames=24,
        required_frames_per_fold=2,
        fold_counts=np.bincount(labels, minlength=4).tolist(),
        tested_indices={axis: list(sites) for axis, sites in zip("XYZ", SITES, strict=True)},
    )
    if clean.sum() < 24 or min(result["fold_counts"]) < 2:
        return result
    raw = raw[clean]
    if prediction is None:
        prediction = held_forecast(
            time[clean], labels, np.ascontiguousarray(raw[:, 0], dtype=float)
        )
    else:
        prediction = prediction[clean]
    stats = score(slot[clean], labels, prediction, raw, masks[clean], ones[clean])
    result.update(
        status="scored",
        axes={
            axis: {key: stats[:, a, :, k].tolist() for k, key in enumerate(METRICS)}
            for a, axis in enumerate("XYZ")
        },
    )
    return result
