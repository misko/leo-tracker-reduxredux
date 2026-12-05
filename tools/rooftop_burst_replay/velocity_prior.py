"""Cross-fitted binary64 position/velocity search for one 200-ms recording axis.

The training objective combines a location anchor, resolution-weighted moving
fraction signs, and an optional smooth empirical component velocity density.
Both models examine the same candidates. Every held-out bit is scored at its
actual received position, including the LSB; training weights never certify bits.
"""

import ctypes
import json
import subprocess
import tempfile
from functools import cache
from pathlib import Path

import numpy as np

from tools.rooftop_burst_replay import xy_motion

HERE = Path(__file__).resolve().parent
PRIOR_PATH = HERE / "velocity_marginals.json"
METHOD = "all64-velocity-prior-v1"
ALGORITHM_NAME = "FULLSAMP01"
SCHEMA = "leo.rooftop-velocity-prior-clock/v1"

BITS = np.arange(64, dtype=np.uint64)
NIBBLES = 1.0 - 2.0 * ((np.arange(16)[:, None] >> np.arange(4)) & 1)
LIMIT = 8_000_000.0
VMAX = 8_000.0
ANCHOR_WEIGHT = 0.15
MODELS = ("weighted", "prior", "local")


@cache
def native():
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "scores.so"
        subprocess.run(
            [
                "c++",
                "-O3",
                "-std=c++17",
                "-ffp-contract=off",
                "-shared",
                "-fPIC",
                str(HERE / "velocity_scores.cc"),
                "-o",
                str(binary),
            ],
            check=True,
        )
        lib = ctypes.CDLL(str(binary))
    double = np.ctypeslib.ndpointer(dtype=np.float64, flags="C_CONTIGUOUS")
    single = np.ctypeslib.ndpointer(dtype=np.float32, flags="C_CONTIGUOUS")
    integer = np.ctypeslib.ndpointer(dtype=np.int32, flags="C_CONTIGUOUS")
    lib.score_tracks.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        double,
        double,
        double,
        integer,
        single,
        double,
    ]
    lib.score_tracks.restype = None
    lib.fit_acceleration_grid.argtypes = [
        double,
        double,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_double,
        ctypes.c_double,
        ctypes.c_double,
        double,
    ]
    lib.fit_acceleration_grid.restype = None
    lib.step_trajectory.argtypes = [
        ctypes.c_int,
        double,
        double,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_double,
        double,
    ]
    lib.step_trajectory.restype = None
    return lib


def signs(positions):
    words = np.ascontiguousarray(positions, dtype=np.float64).view(np.uint64)
    return 1.0 - 2.0 * ((words[..., None] >> BITS) & 1)


def exponent(positions):
    return np.frexp(np.maximum(np.abs(positions), 1.0))[1] - 1


@cache
def location_grid():
    # At this first stage timing is irrelevant. Discard bits below the 2048 m
    # cell width, whose signs at a regular grid center are sampling artifacts.
    dx = 2048.0
    x = np.arange(-LIMIT + dx / 2, LIMIT, dx)
    width = np.exp2(exponent(x)[:, None] + np.arange(52) - 52)
    weights = np.column_stack((width >= dx, np.ones((len(x), 12))))
    # Equal per-bit amplitude: a small coordinate exponent yields fewer stable
    # fractions. It must not receive a bonus for this missing information.
    templates = signs(x) * weights
    return x, templates


def anchors(mean):
    x, templates = location_grid()
    score = templates @ mean
    locations = []
    for _ in range(3):
        i = int(np.argmax(score))
        locations.append(x[i])
        score[np.abs(x - x[i]) <= 2048.0] = -np.inf
    return np.asarray(locations)


def bit_weights(e, span, resolution_m):
    # If the coordinate's phase within a bit cell is unknown, the probability
    # of crossing a boundary is min(1, travel / cell width). The mean |v| of
    # the uniform bounded comparison is 4000 m/s, common to both RF objectives.
    width = np.exp2(e + np.arange(52) - 52)
    transition = np.minimum(1.0, (VMAX / 2) * span / width)
    # Soft reliability as a function of the spatial search resolution; at a
    # fixed uncertainty finer bits have vanishing leverage on a trajectory.
    precision = width**2 / (width**2 + resolution_m**2)
    dynamic = transition * precision
    dynamic /= dynamic.sum()
    anchor = np.r_[1.0 - transition, np.ones(12)]
    anchor /= anchor.sum()
    return dynamic, anchor


@cache
def prior_document(path):
    """Read the archived observer-independent pre-capture satellite-hour marginals."""
    doc = json.loads(Path(path).read_text())
    for axis in ("X", "Y", *(("Z",) if "Z" in doc["counts"] else ())):
        counts = doc["counts"][axis]
        if (
            len(counts) != 64
            or any(not isinstance(c, int) or c < 0 for c in counts)
            or sum(counts) != doc["satellite_hours"]
            or doc["satellite_hours"] <= 0
            or doc["bin_width_mps"] != 250
            or doc["bin_limits_mps"] != [-8000, 8000]
        ):
            raise ValueError("Invalid archived component velocity prior")
    return doc


@cache
def log_prior(path, axis):
    archive = prior_document(path)
    edges = np.arange(-VMAX, VMAX + 250.0, 250.0)
    counts = np.asarray(archive["counts"][axis], dtype=np.float64)
    # One percent uniform mixture retains support across the full search and
    # allows a zero-velocity hypothesis even where the histogram is sparse.
    p = 0.99 * counts / counts.sum() + 0.01 / len(counts)
    return (edges[1:] + edges[:-1]) / 2, np.log(p / p.max())


def centers(x, v, offsets_x, offsets_v):
    dx, dv = np.meshgrid(offsets_x, offsets_v, indexing="ij")
    xx = x[:, None] + dx.ravel()
    vv = v[:, None] + dv.ravel()
    valid = (abs(xx) <= LIMIT) & (abs(vv) <= VMAX)
    return xx[valid], vv[valid]


class Search:
    def __init__(self, times, observations, axis, prior_path):
        self.t = np.ascontiguousarray(times, dtype=np.float64)
        self.obs = observations
        self.prior_v, self.prior_logp = log_prior(str(prior_path), axis)
        self.tables = {}

    def score(self, x, v, resolution, train, arm, mean, span):
        dynamic = np.empty(len(x), dtype=float)
        e = exponent(x)
        for band in np.unique(e):
            select = np.flatnonzero(e == band)
            # The temporal aperture is an acquisition property and does not
            # use any held-out RF signs. It is fixed across all folds.
            key = int(band), resolution
            if key not in self.tables:
                weights, anchor = bit_weights(int(band), span, resolution)
                scaled = self.obs[:, :, :52] * weights
                entries = scaled.reshape(*scaled.shape[:2], 13, 4) @ NIBBLES.T
                lut = np.ascontiguousarray(entries.transpose(1, 0, 2, 3), dtype=np.float32)
                self.tables[key] = lut, anchor
            lut, anchor = self.tables[key]
            xx = np.ascontiguousarray(x[select])
            vv = np.ascontiguousarray(v[select])
            measured = np.empty(len(select), dtype=float)
            native().score_tracks(
                len(select), len(train), xx, vv, self.t, train, lut[arm], measured
            )
            # Stable sign/exponent terms anchor x; at fixed x they never change
            # the score of v. The other terms reflect expected bit transitions.
            dynamic[select] = measured + ANCHOR_WEIGHT * (signs(xx) @ (anchor * mean))
        penalty = np.interp(v, self.prior_v, self.prior_logp) / len(train)
        return dynamic, dynamic + penalty

    def fit(self, held, arm, span, high_seed):
        train = np.ascontiguousarray(np.flatnonzero(~held), dtype=np.int32)
        mean = self.obs[train, arm].mean(axis=0)
        cx = np.r_[anchors(mean), high_seed[0]]
        cv = np.r_[np.zeros(3), high_seed[1]]
        stages = (
            (np.arange(-1152.0, 1153.0, 128.0), np.arange(-VMAX, VMAX + 1, 500.0), 96.0),
            (np.arange(-144.0, 145.0, 16.0), np.arange(-1500.0, 1501.0, 125.0), 12.0),
            (np.arange(-22.0, 23.0, 2.0), np.arange(-375.0, 376.0, 31.25), 2.0),
            (np.arange(-3.0, 3.1, 0.25), np.arange(-93.75, 94.0, 7.8125), 0.5),
        )
        for dx, dv, resolution in stages:
            x, v = centers(cx, cv, dx, dv)
            # The previous winners are included explicitly at offset (0,0).
            # Restore zero and reversed velocity at every retained location.
            x = np.r_[x, cx, cx]
            v = np.r_[v, cv * 0, -cv]
            scores = self.score(x, v, resolution, train, arm, mean, span)
            best = np.array([np.argmax(s) for s in scores])
            keep = np.unique(best)
            # Track the best legacy high-bit candidate in its own neighborhood
            # so ambiguous coarse/fine fractions cannot prune it too soon.
            hx, hv = centers(np.array([high_seed[0]]), np.array([high_seed[1]]), dx, dv)
            high = self.high_score(hx, hv, train, arm, mean)
            j = np.argmax(high)
            high_seed = np.array([hx[j], hv[j]])
            cx, cv = np.r_[x[keep], hx[j]], np.r_[v[keep], hv[j]]
        return np.column_stack((x[best], v[best]))

    def high_score(self, x, v, train, arm, mean):
        if "high" not in self.tables:
            weights = np.r_[np.zeros(37), np.ones(15)]
            scaled = self.obs[:, :, :52] * weights
            entries = scaled.reshape(*scaled.shape[:2], 13, 4) @ NIBBLES.T
            self.tables["high"] = np.ascontiguousarray(
                entries.transpose(1, 0, 2, 3), dtype=np.float32
            )
        out = np.empty(len(x), dtype=float)
        native().score_tracks(
            len(x), len(train), x, v, self.t, train, self.tables["high"][arm], out
        )
        # Sign/exponent provide a midpoint constraint, as for the main objective.
        return out + signs(x)[:, 52:] @ mean[52:]

    def high_seeds(self, assignment):
        step = 256.0
        velocities = xy_motion.fit.VELOCITIES
        loc, score, _ = xy_motion.fit.grid(
            xy_motion.native_grid(),
            self.t,
            assignment,
            self.obs,
            -LIMIT + step / 2,
            step,
            int(2 * LIMIT / step),
            velocities,
            1,
        )
        choices = score[:, :4].argmax(axis=0)
        fold, arm = np.indices(choices.shape)
        return np.stack((loc[choices, fold, arm], velocities[choices]), axis=-1)


def seed(t, archived):
    """Reconstruct the fitted line only from published parameters encoded in its predictions."""
    # Frozen production's dense and coarse grids lie on these common divisors.
    v = np.rint((archived[-1] - archived[0]) / (t[-1] - t[0]) / 31.25) * 31.25
    x = np.rint((archived[0] - v * t[0]) / 2.0) * 2.0
    if not np.array_equal(x + v * t, archived):
        raise ValueError("Cannot reconstruct published training-fold trajectory")
    return x, v


def score_bits(x):
    # Use each sign at most once. Fractions finer than 4 m can flip several times
    # between adjacent candidate midpoints, making their score sensitive to grid phase.
    # Coarser than 1024 m, most signs are unchanged over a 200-ms burst.
    width = np.spacing(max(abs(x), 1.0)) * np.exp2(BITS.astype(float))
    return BITS[(BITS < 52) & (width >= 4) & (width <= 1024)]


def refine(x, v, t, data, bits, coarse_x, coarse_v):
    xx, vv = np.meshgrid(x + coarse_x, v + coarse_v)
    xx, vv = xx.ravel(), vv.ravel()
    allowed = (abs(xx) < 8e6) & (abs(vv) <= 8000)
    xx, vv = xx[allowed], vv[allowed]
    # Prefer the seed, then the smallest physical perturbation when signs tie.
    order = np.argsort((xx - x) ** 2 + (0.1 * (vv - v)) ** 2, kind="stable")
    xx, vv = xx[order], vv[order]
    scores = []
    for first in range(0, len(xx), 48):
        sl = slice(first, first + 48)
        words = np.ascontiguousarray(xx[sl, None] + vv[sl, None] * t, dtype="<f8").view("<u8")
        pred = 1.0 - 2.0 * ((words[..., None] >> bits) & 1)
        scores.extend(np.einsum("cfb,fb->c", pred, data[:, bits], optimize=False))
    k = int(np.argmax(scores))
    return xx[k], vv[k]


def fit_fold(x, v, t_train, obs_train, bits):
    coarse = refine(
        x, v, t_train, obs_train, bits, np.arange(-64, 65, 8), np.arange(-750, 751, 125)
    )
    return refine(
        *coarse, t_train, obs_train, bits, np.arange(-8, 9, 2), np.arange(-125, 126, 31.25)
    )


def local_basin(sampler, train, arm, high, learned):
    mean = sampler.obs[train, arm].mean(0)
    static = anchors(mean)
    xx, vv = centers(
        static, np.zeros(len(static)), np.arange(-1152, 1153, 128), np.arange(-8000, 8001, 500)
    )
    gx, gv = centers(high[:1], high[1:], np.arange(-256, 257, 32), np.arange(-1000, 1001, 250))
    xx, vv = np.r_[xx, gx, learned[:, 0]], np.r_[vv, gv, learned[:, 1]]
    j = np.argmax(sampler.high_score(xx, vv, train, arm, mean))
    x, v = xx[j], vv[j]
    for dx, dv in (
        (np.arange(-144, 145, 16), np.arange(-1500, 1501, 125)),
        (np.arange(-22, 23, 2), np.arange(-375, 376, 31.25)),
    ):
        xx, vv = centers(np.array([x]), np.array([v]), dx, dv)
        j = np.argmax(sampler.high_score(xx, vv, train, arm, mean))
        x, v = xx[j], vv[j]
    return x, v


def summarize(params, evaluations, held_positions, exact, per_frame_exact, slope_tests):
    support = np.logical_and.reduce([s["supported"] for s in evaluations])
    changing = np.logical_and.reduce([s["changing"] for s in evaluations])
    primary = evaluations[0]
    return dict(
        consensus_supported_bits=int(support[0].sum()),
        consensus_changing_bits=int(changing[0].sum()),
        consensus_indices={
            "supported": np.flatnonzero(support[0]).tolist(),
            "changing": np.flatnonzero(changing[0]).tolist(),
        },
        control_supported_indices=[np.flatnonzero(y).tolist() for y in support[1:]],
        control_changing_indices=[np.flatnonzero(y).tolist() for y in changing[1:]],
        held_target_m=held_positions.tolist(),
        fold_midpoint_m=params[..., 0].tolist(),
        fold_velocity_mps=params[..., 1].tolist(),
        primary_scores=primary["score"].tolist(),
        primary_agreement=primary["agreement"].tolist(),
        primary_weakest_margin=primary["weakest_fold_margin"].tolist(),
        primary_exact_27=int(exact[0, 0]),
        primary_exact_64=int(exact[0, 1]),
        primary_matching_64=per_frame_exact.tolist(),
        held_gain_over_zero=slope_tests[:, :, 0].tolist(),
        held_gain_over_reverse=slope_tests[:, :, 1].tolist(),
    )


def fit_axis(times_s, observations, folds, axis, prior_path=PRIOR_PATH, *, midpoint_s=0.1):
    """Return fold-specific fits and held evidence for target/three independently fit controls."""
    t = np.asarray(times_s, dtype=np.float64)
    obs = np.asarray(observations, dtype=np.float64)
    groups = np.asarray(folds, dtype=np.int32)
    if (
        obs.shape != (len(t), 4, 64)
        or groups.shape != (3, len(t))
        or len(t) < 24
        or not np.isfinite(obs).all()
        or not np.isfinite(t).all()
        or not np.all(np.diff(t) > 0)
        or np.any((t < 0) | (t >= 2 * midpoint_s))
        or any(set(f) != set(range(4)) for f in groups)
        or axis not in ("X", "Y")
    ):
        raise ValueError("Invalid clean four-placement inputs or fold assignments")
    sampler = Search(t - midpoint_s, obs, axis, prior_path)
    params = np.zeros((len(MODELS), 3, 4, 4, 2))
    evaluated = [[] for _ in MODELS]
    positions = np.zeros((len(MODELS), 3, len(t), 4))
    exact = np.zeros((len(MODELS), 3, 2), dtype=int)
    matching = np.zeros((len(MODELS), len(t)), dtype=int)
    slope_tests = np.zeros((len(MODELS), 3, 4, 2))
    span = t[-1] - t[0]
    for i, assignment in enumerate(groups):
        seeds = sampler.high_seeds(assignment)
        for f in range(4):
            held = assignment == f
            train = np.ascontiguousarray(np.flatnonzero(~held), dtype=np.int32)
            for arm in range(4):
                fit = sampler.fit(held, arm, span, seeds[f, arm])
                x, v = local_basin(sampler, train, arm, seeds[f, arm], fit)
                local = fit_fold(x, v, sampler.t[train], obs[train, arm], score_bits(x))
                fit = np.vstack((fit, local))
                params[:, i, f, arm] = fit
                for k, (x, v) in enumerate(fit):
                    positions[k, i, held, arm] = x + v * sampler.t[held]
        for k in range(len(MODELS)):
            predicted = signs(positions[k, i])
            evaluated[k].append(xy_motion.evaluate(predicted, obs, assignment))
            # At the same training-only midpoint, compare predicted motion with
            # zero and the opposite slope, on predeclared diagnostic bits 37–42.
            midpoint = params[k, i, assignment, :, 0]
            for j, control in enumerate(
                (midpoint, midpoint - params[k, i, assignment, :, 1] * sampler.t[:, None])
            ):
                contrast = (predicted[:, :, 37:43] - signs(control)[:, :, 37:43]) * obs[:, :, 37:43]
                slope_tests[k, i, :, j] = contrast.mean(axis=(0, 2))
            correct = predicted[:, 0] * obs[:, 0] > 0
            exact[k, i] = [correct[:, 37:].all(axis=1).sum(), correct.all(axis=1).sum()]
            if i == 0:
                matching[k] = correct.sum(axis=1)
    return {
        name: summarize(
            params[k], evaluated[k], positions[k, :, :, 0], exact[k], matching[k], slope_tests[k]
        )
        for k, name in enumerate(MODELS)
    }


def prior_metadata():
    return {k: v for k, v in prior_document(PRIOR_PATH).items() if k != "counts"}


def archived_refinement(times, obs, assignments, archived, *, midpoint_s=0.1):
    """Use the legacy training-only lines as independent initial estimates for a local re-fit."""
    centered = times - midpoint_s
    held_local = np.empty_like(times)
    original_velocities, local_velocities = [], []
    for fold in range(xy_motion.FOLDS):
        held = assignments == fold
        x, v = seed(centered[held], archived[held])
        xx, vv = fit_fold(x, v, centered[~held], obs[~held, 0], score_bits(x))
        original_velocities.append(v)
        local_velocities.append(vv)
        held_local[held] = xx + vv * centered[held]
    return float(np.median(original_velocities)), float(np.median(local_velocities)), held_local


def analyze_axis(times, obs, assignments, axis, legacy_axis, *, midpoint_s=0.1):
    models = fit_axis(times, obs, assignments, axis, midpoint_s=midpoint_s)
    result = models["prior"]
    local = models["local"]
    # Each frame must agree under both objectives and every split. A changed
    # value between frames is allowed and tested separately.
    words = (
        np.concatenate([result["held_target_m"], local["held_target_m"]]).astype("<f8").view("<u8")
    )
    unstable = int(np.bitwise_or.reduce((words ^ words[:1]).ravel()))
    reproducible = {}
    for key in ("supported", "changing"):
        common = set(result["consensus_indices"][key]) & set(local["consensus_indices"][key])
        reproducible[key] = sorted(b for b in common if not (unstable >> b) & 1)

    published = np.asarray(legacy_axis["held_target_m"]["moving"], dtype=np.float64)
    old_v, local_v, local_held = archived_refinement(
        times, obs, assignments[0], published, midpoint_s=midpoint_s
    )
    slopes = np.asarray(result["fold_velocity_mps"])[:, :, 0]
    velocity = float(np.median(slopes[0]))
    span = float(np.ptp(slopes))
    delta = abs(velocity - local_v)
    zero = float(np.min(np.asarray(result["held_gain_over_zero"])[:, 0]))
    reverse = float(np.min(np.asarray(result["held_gain_over_reverse"])[:, 0]))
    hard_words = np.packbits(obs[:, 0] < 0, axis=1, bitorder="little").copy().view("<u8").ravel()
    return dict(
        **result,
        velocity_mps=velocity,
        published_velocity_mps=old_v,
        published_held_target_m=published.tolist(),
        local_held_target_m=local_held.tolist(),
        reproducible_indices=reproducible,
        raw_word_hex=[f"{int(w):016x}" for w in hard_words],
        target_soft=obs[:, 0].tolist(),
        quality=dict(
            passes=span <= 1000 and delta <= 250 and zero > 0 and reverse > 0,
            local_mps=local_v,
            estimator_difference_mps=delta,
            fold_span_mps=span,
            gain_vs_zero=zero,
            gain_vs_reverse=reverse,
        ),
    )


def analyze(data, legacy_motion):
    """Fit the existing decoder's clean paired apertures and whole-frame random splits."""
    result = {
        k: legacy_motion[k]
        for k in (
            "burst",
            "clock",
            "status",
            "eligible_frames",
            "clean_frames",
            "minimum_frames",
            "seeds",
            "time_origin_s",
            "control_placements",
        )
    }
    result.update(
        schema=SCHEMA,
        method=METHOD,
        algorithm_name=ALGORITHM_NAME,
        prior=prior_metadata(),
        bit_indices_lsb0=BITS.tolist(),
        axes={},
    )
    if result["status"] != "analyzed":
        result["reason"] = legacy_motion["reason"]
        return result
    slots = np.flatnonzero(data["eligible"])
    evidence = np.asarray(data["xy_evidence"])
    if evidence.shape != (len(slots), 2, len(xy_motion.fit.ARMS), len(BITS)):
        raise ValueError("Malformed per-frame X/Y evidence")
    valid = np.isfinite(evidence).all(axis=(1, 2, 3))
    slots, evidence = slots[valid], evidence[valid]
    times = np.asarray(data["times"])[slots]
    if not np.array_equal(slots, legacy_motion["slot"]) or not np.array_equal(
        times, legacy_motion["time_s"]
    ):
        raise ValueError("Held-out slots or frame timestamps differ from the legacy reference")
    assignments = np.asarray(legacy_motion["folds"], dtype=np.int32)
    result.update(slot=slots.tolist(), time_s=times.tolist(), folds=assignments.tolist())
    result["axes"] = {
        axis: analyze_axis(
            times,
            evidence[:, i],
            assignments,
            axis,
            legacy_motion["axes"][axis],
            midpoint_s=legacy_motion["time_origin_s"],
        )
        for i, axis in enumerate("XY")
    }
    return result
