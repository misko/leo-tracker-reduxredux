"""Symmetric XYZ fallback for missing FULLSAMP06 trajectories, using only training IQ.

The broad search builds per-axis coordinate prefixes, joins compatible position/velocity
candidates, then refines all three coordinates under the same Earth-fixed orbital prior.
"""

from itertools import product

import numpy as np

from . import fullsamp06_joint as joint

# Each coordinate has the same displacement budget. Synchronous changes from a
# common state avoid deciding an axis's optimum using another axis's earlier move.
STAGES = (
    (4096.0, 192.0),
    (1024.0, 48.0),
    (256.0, 12.0),
    (64.0, 3.0),
    (16.0, 1.5),
    (4.0, 0.75),
    (1.0, 0.375),
    (0.25, 0.125),
    (0.0625, 0.0625),
)
_grid = np.arange(-4, 5)
_p, _v = np.meshgrid(_grid, _grid, indexing="ij")
OFFSETS = np.column_stack((_p.ravel(), _v.ravel()))
OFFSETS = OFFSETS[np.argsort(np.sum(OFFSETS**2, axis=1), kind="stable")]
_accept = np.arange(8)[:, None] & np.array([1, 2, 4])
SUBSETS = np.tile(_accept.astype(bool), (1, 2))
BEAM = 4


def join_modes(pools):
    """Product of all independent measured pairs, plus a shell fallback for each axis."""
    indexes = np.stack(
        np.meshgrid(*(np.arange(len(pool)) for pool in pools), indexing="ij"), axis=-1
    ).reshape(-1, 3)
    selected = np.stack([pool[indexes[:, j]] for j, pool in enumerate(pools)], axis=1)
    pieces = [np.column_stack((selected[:, :, 0], selected[:, :, 1]))]
    # A geocentric radius is used only to suggest starts. All families are checked against
    # the same WGS84 height, visible-site and orbital constraints before their final score.
    radii = np.linalg.norm(joint.SITE) + joint.H0 + np.arange(-8, 12) * 32768.0
    for missing in range(3):
        first, second = [j for j in range(3) if j != missing]
        # The released native lists preserve the separated maxima first and add power-of-two
        # aliases at the end. Use the four highest-ranked direct starts for each measured pair.
        left, right, radius = np.meshgrid(
            np.arange(min(4, len(pools[first]))),
            np.arange(min(4, len(pools[second]))),
            radii,
            indexing="ij",
        )
        a, b = pools[first][left.ravel()], pools[second][right.ravel()]
        square = radius.ravel() ** 2 - a[:, 0] ** 2 - b[:, 0] ** 2
        ok = square > 0
        if not np.any(ok):
            continue
        a, b, absolute = a[ok], b[ok], np.sqrt(square[ok])
        for sign in (1.0, -1.0):
            part = np.empty((len(a), 6))
            part[:, [first, first + 3]] = a
            part[:, [second, second + 3]] = b
            part[:, missing] = absolute * sign
            nearest = np.argmin(abs(part[:, missing, None] - pools[missing][:, 0]), axis=1)
            part[:, missing + 3] = pools[missing][nearest, 1]
            pieces.append(part)
    return np.unique(np.vstack(pieces), axis=0)


def circular_projection(position, velocity):
    """Closest circular inertial velocity in the input tangential direction, expressed in ECEF."""
    radius = np.linalg.norm(position, axis=1, keepdims=True)
    unit = position / radius
    spin = np.cross([0.0, 0.0, joint.OMEGA], position)
    inertial = velocity + spin
    tangent = inertial - np.sum(unit * inertial, axis=1, keepdims=True) * unit
    norm = np.linalg.norm(tangent, axis=1, keepdims=True)
    projected = tangent / np.maximum(norm, 1e-10) * np.sqrt(joint.MU / radius) - spin
    return np.where(norm > 1e-10, projected, velocity)


def velocity_bank(states):
    """Suggest near-tangential and near-circular velocities; retain the original trial."""
    p, v = states[:, :3], states[:, 3:]
    radius = np.linalg.norm(p, axis=1)
    keep = [states]
    dot = np.sum(p * v, axis=1)
    for axis in range(3):
        # Solving for one component only near a singularity is unstable. Use the same eligible
        # states for the Cartesian controls. Every physical axis gets a turn as the free one.
        ok = abs(p[:, axis]) > 0.08 * radius
        for fraction in (0.5, 1.0):
            new = states[ok].copy()
            new[:, 3 + axis] -= fraction * dot[ok] / p[ok, axis]
            keep.append(new)
    ideal = circular_projection(p, v)
    keep.extend(np.column_stack((p, v + gain * (ideal - v))) for gain in (0.5, 1.0))
    bank = np.vstack(keep)
    bank = bank[np.isfinite(joint.orbit_prior(bank))]
    return np.unique(bank, axis=0)


def state_scores(states, axes, step):
    score = joint.orbit_prior(states)
    good = np.flatnonzero(np.isfinite(score))
    if not len(good):
        return score
    p, v = states[good, :3], states[good, 3:]
    acc = joint.acceleration(p, v)
    for j, axis in enumerate(axes):
        score[good] += axis.score(p[:, j], v[:, j], acc[:, j], step, 16)
    return score


def refine_beam(axes, beam):
    for dp, dv in STAGES:
        improved = []
        for base in beam:
            acc = joint.acceleration(base[:3], base[3:])
            update = np.zeros(6)
            for j, axis in enumerate(axes):
                pp = base[j] + OFFSETS[:, 0] * dp
                vv = base[j + 3] + OFFSETS[:, 1] * dv
                best = np.argmax(axis.score(pp, vv, acc[j], dp, 16))
                update[j] = pp[best] - base[j]
                update[j + 3] = vv[best] - base[j + 3]
            improved.append(base + SUBSETS * update)
        candidates = np.unique(np.vstack(improved), axis=0)
        scores = state_scores(candidates, axes, dp)
        beam = joint.ranked_modes(candidates, scores, [dp / 2] * 3 + [dv / 2] * 3, BEAM)
    return beam[0]


FRACTION = np.arange(52, dtype=np.uint64)
HEADER = np.arange(52, 64, dtype=np.uint64)
PAIR_COUNT = 256
MODE_COUNT = 6


def headers(readings, index):
    lo = max(-7_500_000.0, joint.SITE[index] - joint.MAX_DIST)
    hi = min(7_500_000.0, joint.SITE[index] + joint.MAX_DIST)
    options = []
    for sign in (1.0, -1.0):
        for exponent in range(-8, 24):
            anchor = sign * 2.0**exponent
            ends = sorted([anchor, anchor * 2])
            if ends[0] <= hi and ends[1] >= lo:
                word = np.float64(anchor).view(np.uint64)
                expected = 1.0 - 2.0 * ((word >> HEADER) & 1)
                score = expected @ readings[:, 52:].mean(axis=0)
                options.append((score, exponent, sign))
    return sorted(options, reverse=True)[:2]


def decode_prefix(t, signed, exponent, sign, speed):
    width = np.exp2(exponent + FRACTION.astype(float) - 52)
    if speed:
        # Smooth broad cells over their crossing time. Coarse transitions remain localized.
        span = np.minimum(0.5, width / speed / 4.0)
        accum = np.vstack([np.zeros((1, 52)), np.cumsum(signed[:, :52], axis=0)])
        left = np.searchsorted(t, t[:, None] - span, side="left")
        right = np.searchsorted(t, t[:, None] + span, side="right")
        estimates = accum[right, FRACTION] - accum[left, FRACTION]
    else:
        estimates = signed[:, :52]
    bits = (estimates < 0).astype(np.uint64)
    # Sum powers of two as integer fraction fields, then scale exactly as binary64.
    integer = np.sum(bits << FRACTION, axis=1, dtype=np.uint64)
    return np.ldexp(sign * (1.0 + np.ldexp(integer.astype(float), -52)), exponent)


def pair_indices(t):
    # Deterministically sample pairs spanning at least 20% of the observed span.
    left, right = np.triu_indices(len(t), k=1)
    good = t[right] - t[left] >= 0.20 * np.ptp(t)
    left, right = left[good], right[good]
    if len(left) > PAIR_COUNT:
        picked = np.random.default_rng(462131).choice(len(left), PAIR_COUNT, replace=False)
        left, right = left[picked], right[picked]
    return left, right


def lines(t, coordinate, pairs, scale):
    left, right = pairs
    if not len(left):
        return []
    v = (coordinate[right] - coordinate[left]) / (t[right] - t[left])
    p = coordinate[left] - t[left] * v
    ok = abs(v) <= 8200
    design = np.column_stack((np.ones(len(t)), t))
    plain = np.linalg.lstsq(design, coordinate, rcond=None)[0]
    if not np.any(ok):
        return [plain]
    trials = np.column_stack((p[ok], v[ok]))
    residual = abs(trials[:, 0, None] + trials[:, 1, None] * t - coordinate)
    # The broad kernel can recover weak/noisy words, while the narrower kernel
    # differentiates the nearly exact readings obtained on a strong source.
    score = np.mean(
        1.0 / (1.0 + (residual / scale) ** 2) + 0.5 / (1.0 + (residual / (8 * scale)) ** 2), axis=1
    )
    best = joint.ranked_modes(trials, score, [1.0, 2.0], 2)
    candidates = [plain]
    for trial in best:
        candidates.append(trial.copy())
        for _ in range(2):
            residual = (design @ trial - coordinate) / scale
            weight = 1.0 / (1.0 + residual**2)
            trial = np.linalg.lstsq(design * weight[:, None], coordinate * weight, rcond=None)[0]
        candidates.append(trial)
    return candidates


def modes(t, signed, index, axis, pairs):
    guesses = []
    coefficient = -joint.MU / (joint.A + joint.H0) ** 3
    for _, exponent, sign in headers(signed, index):
        for speed in (0.0, 3000.0, 8000.0):
            values = decode_prefix(t, signed, exponent, sign, speed)
            midpoint = np.median(values)
            for quantum in (0.0, 8.0, 64.0):
                sample = values if not quantum else (np.floor(values / quantum) + 0.5) * quantum
                y = sample - 0.5 * coefficient * midpoint * t**2
                guesses.extend(lines(t, y, pairs, max(quantum, 1.0)))
    if not guesses:
        return np.empty((0, 2))
    pool = np.unique(np.round(guesses, 8), axis=0)
    ok = (
        (abs(pool[:, 0] - joint.SITE[index]) <= joint.MAX_DIST)
        & (abs(pool[:, 0]) < 7_500_000.0)
        & (abs(pool[:, 1]) <= 8200.0)
    )
    pool = pool[ok]
    if not len(pool):
        return pool
    p, v = pool.T
    scores = sum(axis.score(p, v, coefficient * p, scale, 16) for scale in (0.125, 4.0, 64.0))
    return joint.ranked_modes(pool, scores, [0.125, 0.25], MODE_COUNT)


def _initial_fit(time, observations):
    t = np.asarray(time)
    soft = np.asarray(observations)
    if t.ndim != 1 or soft.shape != (len(t), 3, 64):
        raise ValueError("Expected midpoint seconds and frame × 3 × 64 signed evidence")
    if not np.isfinite(t).all() or not np.isfinite(soft).all() or np.any(abs(t) > 0.51):
        raise ValueError("Inputs must be finite and within one second")
    if len(t) < 4 or np.ptp(t) <= 0 or np.any(np.all(soft == 0, axis=(0, 2))):
        return None
    order = np.argsort(t, kind="stable")
    t, soft = t[order], np.clip(soft[order], -1, 1)
    axes = [joint.Axis(t, soft[:, j]) for j in range(3)]
    pairs = pair_indices(t)
    pools = [modes(t, soft[:, j], j, axis, pairs) for j, axis in enumerate(axes)]
    if any(len(pool) == 0 for pool in pools):
        return None
    bank = velocity_bank(join_modes(pools))
    if not len(bank):
        return None
    subset = np.linspace(0, len(t) - 1, min(16, len(t)), dtype=int)
    short = [joint.Axis(t[subset], soft[subset, j]) for j in range(3)]
    # Protect candidates strong at either fine or coarse RF resolution through pruning.
    retained = []
    for scale in (0.125, 32.0):
        values = state_scores(bank, short, scale)
        retained.append(joint.ranked_modes(bank, values, [0.125] * 3 + [0.25] * 3, 16))
    bank = np.unique(np.vstack(retained), axis=0)
    scores = state_scores(bank, axes, 0.125) + state_scores(bank, axes, 8.0)
    beam = joint.ranked_modes(bank, scores, [0.125] * 3 + [0.25] * 3, BEAM)
    grid_winner = refine_beam(axes, beam)
    finals = np.vstack([beam, grid_winner])
    best = finals[np.argmax(state_scores(finals, axes, 0.0625))]
    return np.stack((best[:3], best[3:], joint.acceleration(best[:3], best[3:])))


COMBINE = np.array(list(product((0, 1), repeat=3)), dtype=bool)


def fine_scores(p, v, axes, step):
    a = joint.acceleration(p, v)
    values = joint.orbit_prior(np.column_stack((p, v)))
    for j in range(3):
        values += axes[j].score(p[:, j], v[:, j], a[:, j], step, 10000)
    return values


def refine(state, axes, offsets, steps):
    """Propose updates on all axes at once and test each subset with the full objective."""
    p, v = state[:2].copy()
    for step in steps:
        a = joint.acceleration(p, v)
        shifts_p = offsets[:, :1] * step
        shifts_v = offsets[:, 1:] * (2 * step)
        proposed_p, proposed_v = p + shifts_p, v + shifts_v
        picks = [
            np.argmax(axis.score(proposed_p[:, j], proposed_v[:, j], a[j], step, 10000))
            for j, axis in enumerate(axes)
        ]
        new_p, new_v = proposed_p[picks, np.arange(3)], proposed_v[picks, np.arange(3)]
        p_grid, v_grid = np.where(COMBINE, new_p, p), np.where(COMBINE, new_v, v)
        scores = fine_scores(p_grid, v_grid, axes, step)
        best = np.argmax(scores)
        if np.isfinite(scores[best]):
            p, v = p_grid[best], v_grid[best]
    return np.stack((p, v, joint.acceleration(p, v)))


def fit(centered_time, target, offsets, steps):
    """Return the complete midpoint state from the three outer training folds."""
    order = np.argsort(centered_time, kind="stable")
    times, measured = centered_time[order], target[order]
    seed = _initial_fit(times, measured)
    if seed is None:
        return None
    axes = [joint.Axis(times, measured[:, axis]) for axis in range(3)]
    return refine(seed, axes, offsets, steps)
