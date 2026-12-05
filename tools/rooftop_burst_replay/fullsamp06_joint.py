"""Paired training-only, near-circular Earth-fixed state search for a one-second recording.

Both arms start from the same X/Y proposals and the same orbital height and
radial-velocity grid. The ablation removes the Z RF likelihood. No timestamp,
catalog, satellite identity or full-window axis fit is accepted by this API.
"""

import ctypes
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
MU, OMEGA = 3.986004418e14, 7.292115e-5
A, E2 = 6378137.0, 6.6943799901413165e-3
H0 = 485285.023  # One vote per candidate spacecraft from the previous ten hours.
B = A * np.sqrt(1 - E2)
LAT, LON = np.deg2rad([37.84905628, -122.48575490])
NORMAL = np.array([np.cos(LAT) * np.cos(LON), np.cos(LAT) * np.sin(LON), np.sin(LAT)])
N = A / np.sqrt(1 - E2 * NORMAL[2] ** 2)
SITE = N * NORMAL * [1, 1, 1 - E2]
MAX_DIST = np.sqrt((A + 850_000) ** 2 - (B - 1_000) ** 2)
NIBBLE = 1.0 - 2.0 * ((np.arange(16)[:, None] >> np.arange(4)) & 1)
F64 = np.ctypeslib.ndpointer(dtype=np.float64, flags="C_CONTIGUOUS")
F32 = np.ctypeslib.ndpointer(dtype=np.float32, flags="C_CONTIGUOUS")
PRIOR_WEIGHT = 0.018


@lru_cache(maxsize=1)
def native():
    # The station installs application source read-only. Keep the temporary shared
    # library mapped by ctypes after removing its filesystem entry.
    with tempfile.TemporaryDirectory() as tmp:
        so = Path(tmp) / "joint_xyz.so"
        subprocess.run(
            [
                "c++",
                "-O3",
                "-ffp-contract=off",
                "-std=c++17",
                "-shared",
                "-fPIC",
                str(HERE / "fullsamp06_scores.cc"),
                "-o",
                str(so),
            ],
            check=True,
        )
        fn = ctypes.CDLL(str(so)).joint_axis_scores
    fn.restype = None
    fn.argtypes = [ctypes.c_int] * 3 + [F64] * 5 + [F32, F64]
    return fn


def acceleration(p, v):
    """Short-arc two-body acceleration in a frame rotating with the Earth."""
    p, v = np.asarray(p), np.asarray(v)
    a = -MU * p / np.linalg.norm(p, axis=-1, keepdims=True) ** 3
    a[..., 0] += 2 * OMEGA * v[..., 1] + OMEGA**2 * p[..., 0]
    a[..., 1] += -2 * OMEGA * v[..., 0] + OMEGA**2 * p[..., 1]
    return a


class Axis:
    def __init__(self, t, obs):
        self.t = t
        self.obs = obs
        self.tables = {}
        self.bins = {}

    def bin(self, limit):
        limit = min(limit, len(self.t))
        if limit not in self.bins:
            idx = np.linspace(0, len(self.t), limit + 1, dtype=int)
            sizes = np.diff(idx)
            tt = np.ascontiguousarray(np.add.reduceat(self.t, idx[:-1]) / sizes)
            # Preserve true frame counts when replacing a bin by its mean time.
            oo = np.add.reduceat(self.obs, idx[:-1], axis=0) / len(self.t)
            self.bins[limit] = tt, 0.5 * tt**2, oo
        return self.bins[limit]

    def score(self, p, v, a, step, limit):
        p, v, a = np.broadcast_arrays(p, v, a)
        out = np.empty(len(p))
        e = np.frexp(np.maximum(1, abs(p)))[1] - 1
        # A bin longer than a bit crossing scrambles its mean phase even for
        # a noiseless trajectory. Keep native times at fine resolutions.
        limit = max(limit, int(np.ceil(np.ptp(self.t) * 8200 / step)))
        t, t2, obs = self.bin(limit)
        for exponent in np.unique(e):
            ii = np.flatnonzero(e == exponent)
            key = int(exponent), float(step), len(t)
            if key not in self.tables:
                width = np.exp2(float(exponent) + np.arange(52) - 52)
                # Coarser stages cannot place narrow bit cells. Broad cells
                # constrain location, while moving cells also constrain velocity.
                w = np.where(
                    width >= step * 2.0, np.where(width < max(step * 24, 2048), 1.0, 0.35), 0.0
                )
                w = np.r_[w, np.full(12, 0.60)]
                w /= w.sum()
                lut = (obs * w).reshape(len(t), 16, 4) @ NIBBLE.T
                self.tables[key] = (
                    int(np.flatnonzero(w)[0] // 4),
                    np.ascontiguousarray(lut, dtype="f4"),
                )
            first, lut = self.tables[key]
            scores = np.empty(len(ii))
            native()(
                len(ii),
                len(t),
                first,
                *(np.ascontiguousarray(x[ii], dtype="f8") for x in (p, v, a)),
                t,
                t2,
                lut,
                scores,
            )
            out[ii] = scores
        return out


def ranked_modes(values, score, scales, limit):
    """Keep separated training-score peaks; stable ties preserve a common prior seed."""
    valid = np.flatnonzero(np.isfinite(score))
    if not len(valid):
        return np.empty((0, values.shape[1]))
    # Argmax-and-suppress avoids a full sort on the dense altitude grid.
    active = score.copy()
    result = []
    for _ in range(limit):
        j = np.argmax(active)
        if not np.isfinite(active[j]):
            break
        result.append(values[j])
        close = np.all(np.abs(values - values[j]) <= scales, axis=1)
        active[close] = -np.inf
    return np.array(result)


def axis_pool(axis, j):
    lo = max(-7_500_000.0, SITE[j] - MAX_DIST)
    hi = min(7_500_000.0, SITE[j] + MAX_DIST)
    locations = np.arange(np.floor(lo / 2048) * 2048 + 1024, hi + 2048, 2048)
    vv = np.array(
        [0.0, 1500.0, -1500.0, 3000.0, -3000.0, 4500.0, -4500.0, 6000.0, -6000.0, 7500.0, -7500.0]
    )
    p, v = np.meshgrid(locations, vv, indexing="ij")
    modes = np.column_stack([p.ravel(), v.ravel()])
    # One-axis seed acceleration uses only a generic gravity scale. Coupled
    # scoring below recomputes all components from the complete candidate.
    gravity = -MU / (A + H0) ** 3 + OMEGA**2
    stages = [
        (2048.0, 1500.0, 0, 0, 8),
        (256.0, 250.0, 5, 6, 16),
        (32.0, 40.0, 7, 7, 32),
        (4.0, 6.0, 7, 8, 48),
        (0.5, 1.0, 7, 7, 64),
        (0.0625, 0.125, 7, 7, 96),
    ]
    for step, dv, nx, nv, limit in stages:
        if nx:
            if step in (256.0, 32.0):
                # A nearly static high bit has no measurable velocity sign.
                # Retain zero and reversed directions through disambiguation.
                modes = np.unique(np.vstack([modes, modes * [1, -1], modes * [1, 0]]), axis=0)
            dx, sv = np.meshgrid(
                np.arange(-nx, nx + 1) * step, np.arange(-nv, nv + 1) * dv, indexing="ij"
            )
            offsets = np.column_stack([dx.ravel(), sv.ravel()])
            modes = (modes[:, None, :] + offsets).reshape(-1, 2)
        p, v = modes.T
        score = axis.score(p, v, gravity * p, step, limit)
        score[(p < lo) | (p > hi) | (abs(v) > 8200)] = -np.inf
        modes = ranked_modes(modes, score, [step * 2.1, dv * 2.1], 5)
    # Powers of two preserve binary64 fraction signs. Offer these aliases to
    # the joint orbital geometry as well as models with a well-observed exponent.
    modes = np.vstack([modes, modes * 0.5, modes * 2])
    return modes[(modes[:, 0] >= lo) & (modes[:, 0] <= hi) & (abs(modes[:, 1]) <= 8200)]


def orbit_prior(states):
    p, v = states[:, :3], states[:, 3:]
    rad = np.linalg.norm(p, axis=1)
    # Bowring latitude and ellipsoid height for the receiver's WGS84 shell.
    rho = np.hypot(p[:, 0], p[:, 1])
    theta = np.arctan2(p[:, 2] * A, rho * B)
    phi = np.arctan2(
        p[:, 2] + (A * A - B * B) / B * np.sin(theta) ** 3, rho - E2 * A * np.cos(theta) ** 3
    )
    si, co = np.sin(phi), np.cos(phi)
    h = rho * co + p[:, 2] * si - A * np.sqrt(1 - E2 * si**2)
    rv = np.sum(p * v, axis=1) / rad
    vi = v.copy()
    vi[:, 0] -= OMEGA * p[:, 1]
    vi[:, 1] += OMEGA * p[:, 0]
    speed = np.linalg.norm(vi, axis=1)
    visible = np.sum((p - SITE) * NORMAL, axis=1) > 0
    dv = speed - np.sqrt(MU / rad)
    admissible = visible & (h > 225_000) & (h < 850_000) & (abs(rv) < 550) & (abs(dv) < 1_750)

    # Smooth robust losses reduce overconfidence in a single height shell.
    def rho_loss(x):
        return np.sqrt(1 + x * x) - 1

    cost = rho_loss((h - H0) / 40_000.0) + rho_loss(rv / 75.0) + rho_loss(dv / 250.0)
    return np.where(admissible, -PRIOR_WEIGHT * cost, -np.inf)


HEIGHT_RATES = (0.0, -150.0, -75.0, -25.0, 25.0, 75.0, 150.0)


def shell_heights():
    heights = np.r_[H0, H0 + np.arange(-64, 91, dtype=float) * 4096.0]
    heights = np.unique(heights[(heights > 225000) & (heights < 850000)])
    return np.r_[H0, heights[heights != H0]]


def seed_bank(xm, ym):
    """Generate both hemispheres on WGS84 height levels and near-tangent velocity levels."""
    xp, yp = np.meshgrid(np.arange(len(xm)), np.arange(len(ym)), indexing="ij")
    xy = np.column_stack((xm[xp.ravel(), 0], ym[yp.ravel(), 0]))
    vv = np.column_stack((xm[xp.ravel(), 1], ym[yp.ravel(), 1]))
    heights = shell_heights()
    rho = np.hypot(xy[:, 0], xy[:, 1])[:, None]
    h = heights[None, :]
    normal = np.full((len(xy), len(heights)), A)
    for _ in range(4):
        co = rho / (normal + h)
        si = np.sqrt(np.maximum(0, 1 - co * co))
        normal = A / np.sqrt(1 - E2 * si * si)
    zp = (normal * (1 - E2) + h) * si
    si = np.where(co < 1, si, 0)
    i, j = np.nonzero(si > 0.08)
    pieces = []
    for north in (1, -1):
        z = north * zp[i, j]
        upz = north * si[i, j]
        horizontal = np.sum(xy[i] * vv[i], axis=1) / np.maximum(rho[i, 0], 1.0)
        tangent = -co[i, j] * horizontal / upz
        # Vertical motion on a fixed geodetic height shell, with a grid
        # allowing departure from exact tangency in either direction.
        for height_rate in HEIGHT_RATES:
            vz = tangent + height_rate / upz
            pieces.append(np.column_stack((xy[i], z, vv[i], vz)))
    if not pieces:
        return np.empty((0, 6))
    states = np.concatenate(pieces)
    return states[np.isfinite(orbit_prior(states))]


def joint_score(states, axes, z_weight, step, cap, *, shell_axis=2):
    score = orbit_prior(states)
    valid = np.flatnonzero(np.isfinite(score))
    if not len(valid):
        return score
    p, v = states[valid, :3], states[valid, 3:]
    acc = acceleration(p, v)
    for j in range(3):
        w = z_weight if j == shell_axis else 1.0
        if not w:
            continue
        # Each arm shares the same accuracy for scoring the better-localized
        # X/Y modes. At coarse Z stages, curvature changes between height
        # seeds affect X/Y by millimetres. Round acceleration to 0.1 m/s²
        # there so common X/Y proposals need only be scored once.
        if step >= 16 and j != shell_axis:
            inp = np.column_stack([p[:, j], v[:, j], np.round(acc[:, j], 1)])
            unique, inv = np.unique(inp, return_inverse=True, axis=0)
            term = axes[j].score(*unique.T, 4.0, 32)[inv]
        else:
            res = step if j == shell_axis else min(step, 4.0)
            term = axes[j].score(p[:, j], v[:, j], acc[:, j], res, cap)
        score[valid] += w * term
    return score


def search_arm(bank, axes, z_weight, *, order=(0, 1, 2)):
    if not len(bank):
        return None
    stages = [
        (4096.0, 150.0, 0, 0, 8),
        (1024.0, 80.0, 6, 3, 12),
        (128.0, 16.0, 7, 6, 24),
        (16.0, 4.0, 7, 6, 40),
        (2.0, 0.75, 7, 6, 64),
        (0.25, 0.125, 7, 7, 96),
        (0.03125, 0.03125, 7, 6, 128),
    ]
    states = bank
    missing = order[2]
    for step, dv, nz, nv, cap in stages:
        if nz:
            dz, small_v = np.meshgrid(
                np.arange(-nz, nz + 1) * step, np.arange(-nv, nv + 1) * dv, indexing="ij"
            )
            offsets = np.zeros((dz.size, 6))
            offsets[:, missing] = dz.ravel()
            offsets[:, missing + 3] = small_v.ravel()
            states = (states[:, None, :] + offsets).reshape(-1, 6)
        score = joint_score(states, axes, z_weight, step, cap, shell_axis=missing)
        scales = [1.0] * 3 + [5.0] * 3
        scales[missing], scales[missing + 3] = step * 1.5, dv * 1.5
        states = ranked_modes(states, score, scales, 5)
        if not len(states):
            return None
    # Joint coordinate descent re-evaluates the complete three-axis RF and
    # orbital likelihood when a component changes, including curvature.
    wiggle = np.arange(-2, 3)
    for dx, dv in ((0.25, 0.5), (0.03125, 0.0625)):
        for j in order:
            xx, vv = np.meshgrid(wiggle * dx, wiggle * dv)
            off = np.zeros((xx.size, 6))
            off[:, j] = xx.ravel()
            off[:, j + 3] = vv.ravel()
            pts = (states[:, None, :] + off).reshape(-1, 6)
            sc = joint_score(pts, axes, z_weight, 0.0625, 10000, shell_axis=missing)
            states = ranked_modes(pts, sc, [0.1, 0.1, 0.1, 0.2, 0.2, 0.2], 5)
    scores = joint_score(states, axes, z_weight, 0.0625, 10000, shell_axis=missing)
    j = int(np.argmax(scores))
    return states[j], scores[j]


def pack(result, reason=None):
    if result is None:
        return dict(
            status=reason or "no_visible_feasible_state",
            position_m=[float("nan")] * 3,
            velocity_mps=[float("nan")] * 3,
            acceleration_mps2=[float("nan")] * 3,
            score=float("nan"),
        )
    q, score = result
    return dict(
        status="fit",
        position_m=q[:3].tolist(),
        velocity_mps=q[3:].tolist(),
        acceleration_mps2=acceleration(q[:3], q[3:]).tolist(),
        score=float(score),
    )


def fit_pair(t_train, observations_train):
    t = np.asarray(t_train, dtype="f8")
    obs = np.asarray(observations_train, dtype="f8")
    if obs.shape != (len(t), 3, 64) or t.ndim != 1 or not np.isfinite(t).all():
        raise ValueError("Expected training seconds and a [frames,XYZ,64] RF array")
    if np.any((t < 0) | (t > 1.01)):
        raise ValueError("Times must be seconds since the start of the one-second recording")
    obs = np.clip(np.nan_to_num(obs, nan=0.0, posinf=0.0, neginf=0.0), -1.0, 1.0)
    if len(t) < 4 or np.ptp(t) <= 0 or any(not np.any(obs[:, i]) for i in range(2)):
        return {k: pack(None, "insufficient_xy") for k in ("without_z", "with_z")}
    order = np.argsort(t, kind="stable")
    axes = [Axis(t[order] - 0.5, obs[order, i]) for i in range(3)]
    bank = seed_bank(axis_pool(axes[0], 0), axis_pool(axes[1], 1))
    return {
        key: pack(search_arm(bank, axes, w)) for key, w in (("without_z", 0.0), ("with_z", 1.0))
    }
