"""Choose between the joint XYZ solution and a second X/Y velocity basin on inner frames."""

import hashlib

import numpy as np

from . import fullsamp06_joint as joint
from . import velocity_prior

SELECTION_BITS = np.arange(30, 46, dtype=np.uint64)
INNER_SEED = "FS06-velocity-inner-v1"
_dx, _dv = np.meshgrid(np.arange(-4, 5), np.arange(-4, 5), indexing="ij")
OFFSETS = np.column_stack((_dx.ravel(), _dv.ravel()))
OFFSETS = OFFSETS[np.argsort(np.sum(OFFSETS**2, axis=1), kind="stable")]


def _axes(time, soft):
    average = np.clip(soft[:, :, 0].mean(axis=1, dtype=np.float32), -1, 1)
    return [joint.Axis(time, average[:, axis]) for axis in range(3)]


def _axis_seeds(time, readout, incumbent, axis, index, acceleration, prior_path):
    # Three magnitude anchors from the legacy global position search plus
    # the midpoint and velocity found by the incumbent on the same training set.
    protected = incumbent[[index, index + 3]]
    search = velocity_prior.Search(time, readout[:, None], "XYZ"[index], prior_path)
    rows = np.arange(len(time), dtype=np.int32)
    learned = search.fit(np.zeros(len(time), dtype=bool), 0, np.ptp(time), protected.copy())
    local = velocity_prior.local_basin(search, rows, 0, protected, learned)
    seeds = []
    for proposal in (learned[1], np.asarray(local)):
        for scale in (1.0, 0.5, 2.0):
            p, v = proposal * scale
            if abs(p - joint.SITE[index]) > joint.MAX_DIST or abs(p) > 7_500_000 or abs(v) > 8_200:
                continue
            for step, speed_step in ((4.0, 8.0), (0.5, 1.0), (0.0625, 0.125)):
                modes = np.array([p, v]) + OFFSETS * [step, speed_step]
                score = axis.score(modes[:, 0], modes[:, 1], acceleration, step, 10000)
                p, v = modes[np.argmax(score)]
            seeds.append([p, v])
    return np.unique(seeds, axis=0) if seeds else np.empty((0, 2))


def _xy_seeds(time, readout, incumbent, axis, index, acceleration):
    return _axis_seeds(time, readout, incumbent, axis, index, acceleration, velocity_prior.PRIOR_PATH)


def _incumbent(axes):
    bank = joint.seed_bank(joint.axis_pool(axes[0], 0), joint.axis_pool(axes[1], 1))
    result = joint.search_arm(bank, axes, 1.0)
    return None if result is None else result[0]


def _alternate(time, soft, axes, incumbent):
    acceleration = joint.acceleration(incumbent[:3], incumbent[3:])
    xy = [
        _xy_seeds(time, soft[:, 0, 0, j], incumbent, axes[j], j, acceleration[j]) for j in range(2)
    ]
    if any(len(seeds) == 0 for seeds in xy):
        return None
    bank = joint.seed_bank(*xy)
    # A velocity change can leave Z position essentially fixed. In addition
    # to the full shell search, try the incumbent Z with three Vz hypotheses.
    z = incumbent[2]
    if abs(z) >= 1:
        extra = []
        radial = np.dot(incumbent[:3], incumbent[3:]) / z
        for x, vx in xy[0]:
            for y, vy in xy[1]:
                tangent = -(x * vx + y * vy) / z
                for vz in (incumbent[5], tangent, tangent + radial):
                    extra.append([x, y, z, vx, vy, vz])
        extra = np.asarray(extra)
        bank = np.concatenate((bank, extra[np.isfinite(joint.orbit_prior(extra))]))
    result = joint.search_arm(bank, axes, 1.0)
    return None if result is None else result[0]


def inner_holdout(recording, receiver_ms):
    unique, inverse = np.unique(receiver_ms, return_inverse=True)

    def rank(index):
        return hashlib.sha256(f"{INNER_SEED}/{recording}/{unique[index]}".encode()).digest()

    order = sorted(range(len(unique)), key=rank)
    held = np.zeros(len(unique), dtype=bool)
    held[order[: max(1, round(len(order) / 4))]] = True
    return held[inverse]


def _scores(state, time, soft):
    acceleration = joint.acceleration(state[:3], state[3:])
    position = state[:3] + time[:, None] * state[3:] + 0.5 * time[:, None] ** 2 * acceleration
    words = np.ascontiguousarray(position).view(np.uint64)
    sign = 1.0 - 2.0 * ((words[..., None] >> SELECTION_BITS) & 1)
    observed = np.clip(soft.mean(axis=1, dtype=np.float32), -1.0, 1.0)[..., SELECTION_BITS]
    score = (sign[:, None] * observed).mean(axis=(0, 2, 3))
    return np.array([score[0], score[0] - score[1:].mean()])


def select_fold(time, soft, millis, recording, incumbent):
    """Accept only outer-training data. Return chosen state, change flag, reason and score deltas.

    Time is centered on the capture midpoint. Soft projections have axes
    frame, reader, placement, XYZ, and bit (LSB first). Ties retain the incumbent.
    """
    held = inner_holdout(recording, millis)
    missing = np.full(4, np.nan)
    if held.sum() < 4 or (~held).sum() < 12:
        return incumbent, False, "sparse_inner", missing
    train_time, train_soft = time[~held], soft[~held]
    inner_axes = _axes(train_time, train_soft)
    inner_original = _incumbent(inner_axes)
    if inner_original is None:
        return incumbent, False, "inner_no_incumbent", missing
    inner_new = _alternate(train_time, train_soft, inner_axes, inner_original)
    if inner_new is None:
        return incumbent, False, "inner_no_alternate", missing
    inner_gain = _scores(inner_new, time[held], soft[held]) - _scores(
        inner_original, time[held], soft[held]
    )
    deltas = np.r_[inner_gain, [np.nan, np.nan]]
    if not np.all(inner_gain > 0):
        return incumbent, False, "inner_kept_incumbent", deltas
    new = _alternate(time, soft, _axes(time, soft), incumbent)
    if new is None:
        return incumbent, False, "outer_no_alternate", deltas
    deltas[2:] = _scores(new, time, soft) - _scores(incumbent, time, soft)
    if not np.all(deltas[2:] > 0):
        return incumbent, False, "outer_kept_incumbent", deltas
    return new, True, "alternate", deltas
