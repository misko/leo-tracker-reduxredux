"""Three orientations of the original two-coordinate RF and shell seed search."""

import numpy as np

from . import fullsamp06_joint as joint
from . import fullsamp06_symmetric as symmetric


PAIRS = ("XY", "XZ", "YZ")
ORDERS = ((0, 1, 2), (0, 2, 1), (1, 2, 0))
JOINT_SCORE_STEP_M = 0.0625


def pair_bank(pools, order):
    """Complete a pair's measured position/velocity at the released WGS84 height rates."""
    first, second, missing = order
    if missing == 2:
        return joint.seed_bank(pools[first], pools[second])

    # XZ and YZ both fix one horizontal component and the physical polar Z.
    # At a trial height, z = (N(1-e²)+h) sin(phi). Resolve geodetic latitude
    # first, then use the horizontal circle rho = (N+h) cos(phi).
    assert first in (0, 1) and second == 2 and missing == 1 - first
    horiz, vert = pools[first], pools[second]
    hp, zp = np.meshgrid(np.arange(len(horiz)), np.arange(len(vert)), indexing="ij")
    hpos, hvel = horiz[hp.ravel()].T
    zpos, zvel = vert[zp.ravel()].T
    height = joint.shell_heights()[None, :]
    normal = np.full((len(hpos), height.size), joint.A)
    for _ in range(4):
        sin_lat = zpos[:, None] / (normal * (1 - joint.E2) + height)
        normal = joint.A / np.sqrt(1 - joint.E2 * np.clip(sin_lat, -1.0, 1.0) ** 2)
    equatorial = normal + height
    known_up = hpos[:, None] / equatorial
    missing_up_sq = 1.0 - sin_lat**2 - known_up**2
    # As in the original XY search, do not divide by an ill-conditioned normal component.
    row, col = np.nonzero(missing_up_sq > 0.08**2)
    root = np.sqrt(missing_up_sq[row, col])
    if not len(root):
        return np.empty((0, 6))
    known_vertical_rate = known_up[row, col] * hvel[row] + sin_lat[row, col] * zvel[row]
    states = np.empty((len(row), 6))
    states[:, first], states[:, second] = hpos[row], zpos[row]
    states[:, first + 3], states[:, second + 3] = hvel[row], zvel[row]
    banks = []
    for hemisphere in (1, -1):
        up = hemisphere * root
        states[:, missing] = equatorial[row, col] * up
        for rate in joint.HEIGHT_RATES:
            states[:, missing + 3] = (rate - known_vertical_rate) / up
            banks.append(states[np.isfinite(joint.orbit_prior(states))])
    return np.concatenate(banks)


def fit(time, target, offsets, steps):
    """Fit from outer-training measurements only. Return states, winning index, scores and sizes.

    The three independently refined rows are XY, XZ, YZ in that order. A row is
    a 3×3 array of midpoint (p, v, a) in physical XYZ order, or all NaN if absent.
    Scores use identical RF weights and soft orbital costs on every candidate.
    """
    time = np.asarray(time, dtype="f8")
    measured = np.asarray(target, dtype="f8")
    if time.ndim != 1 or measured.shape != (len(time), 3, 64):
        raise ValueError("Expected midpoint-relative seconds and training RF on XYZ and 64 bits")
    if not np.isfinite(time).all() or np.any(abs(time) > 0.5) or not np.isfinite(measured).all():
        raise ValueError("Expected finite measurements within the centered one-second window")
    states = np.full((3, 3, 3), np.nan)
    scores = np.full(3, -np.inf)
    sizes = np.zeros(3, dtype=int)
    if len(time) < 4 or np.ptp(time) <= 0:
        return states, -1, scores, sizes
    idx = np.argsort(time, kind="stable")
    axes = [joint.Axis(time[idx], np.clip(measured[idx, j], -1.0, 1.0)) for j in range(3)]
    pools = [joint.axis_pool(axis, j) if np.any(axis.obs) else np.empty((0, 2))
             for j, axis in enumerate(axes)]
    for i, order in enumerate(ORDERS):
        first, second, _ = order
        if not len(pools[first]) or not len(pools[second]):
            continue
        bank = pair_bank(pools, order)
        sizes[i] = len(bank)
        result = joint.search_arm(bank, axes, 1.0, order=order)
        if result is None:
            continue
        values, _ = result
        seed = np.stack((values[:3], values[3:], joint.acceleration(values[:3], values[3:])))
        states[i] = symmetric.refine(seed, axes, offsets, steps)
    valid = np.isfinite(states).all(axis=(1, 2))
    if not np.any(valid):
        return states, -1, scores, sizes
    scores[valid] = symmetric.fine_scores(
        states[valid, 0], states[valid, 1], axes, JOINT_SCORE_STEP_M
    )
    return states, int(np.argmax(scores)), scores, sizes
