"""Compare binary64 X/Y motion templates using interleaved, held-out rooftop frames."""

import hashlib
import tempfile
from functools import cache

import numpy as np

from tools.rooftop_burst_replay.minute_fields import fit

SEED = "xy-random-frame-20261130-v1"
SEEDS = (SEED, SEED + "/2", SEED + "/3")
BITS = np.arange(29, 64, dtype=np.uint64)
BANDS = {"fit": (37, 63), "dynamic": (37, 42), "extrapolated": (29, 36)}
MODELS = ("static", "moving", "free_bit")
FOLDS = 4
MIN_FRAMES = FOLDS * 2 * 3  # Each fold must be able to contain three observations of each sign.


@cache
def native_grid():
    """Load one grid for this analyzer process. dlopen retains its mapping after unlink."""
    with tempfile.TemporaryDirectory(prefix="rooftop-xy-grid-") as tmp:
        return fit.compile_grid(tmp)


def frame_folds(burst, number, slots, seed, *, groups=FOLDS):
    """Hash the physical slot labels; each frame always stays together across fields and arms."""
    ranked = sorted(
        range(len(slots)),
        key=lambda j: hashlib.sha256(f"{seed}/{burst}/{number}/{slots[j]}".encode()).digest(),
    )
    folds = np.empty(len(slots), dtype=np.int32)
    folds[ranked] = np.arange(len(slots)) % groups
    return folds


def held_predictions(study, t, folds):
    """Generate each model's coordinates strictly from fits on that frame's training complement."""
    positions = np.full((len(t), len(fit.ARMS), 2), np.nan, dtype="<f8")
    for row in study["folds"]:
        held = folds == row["fold"]
        arm = fit.ARMS.index(row["arm"])
        for m, model in enumerate(MODELS[:2]):
            pos = row[model]
            positions[held, arm, m] = pos["x_m"] + pos["v_mps"] * t[held]
    if not np.isfinite(positions).all():
        raise ValueError("incomplete out-of-fold coordinate predictions")
    return positions


def free_signs(obs, folds):
    signs = np.empty_like(obs)
    for fold in range(FOLDS):
        held = folds == fold
        signs[held] = np.where(obs[~held].sum(axis=0) < 0, -1, 1)
    return signs


def evaluate(signs, obs, folds):
    """Score the target and three independently fitted controls using identical held frames."""
    values = signs * obs  # frame, placement, bit
    scores = np.stack([values[folds == f].mean(axis=0) for f in range(FOLDS)])
    margins = np.empty_like(scores)
    for arm in range(len(fit.ARMS)):
        others = [i for i in range(len(fit.ARMS)) if i != arm]
        margins[:, arm] = scores[:, arm] - scores[:, others].max(axis=1)
    weakest_margin = margins.min(axis=0)
    supported = (scores.min(axis=0) > 0) & (weakest_margin > 0)
    changing = supported.copy()
    for sign in (-1, 1):
        matches = signs == sign
        changing &= np.logical_and.reduce(
            [matches[folds == f].sum(axis=0) >= 3 for f in range(FOLDS)]
        )
        changing &= (values * matches).sum(axis=0) > 0
    return dict(
        score=values.mean(axis=0),
        agreement=((values > 0) + 0.5 * (values == 0)).mean(axis=0),
        supported=supported,
        changing=changing,
        weakest_fold_margin=weakest_margin,
    )


def primary_result(study, positions, results):
    bands = {}
    for band, (low, high) in BANDS.items():
        selected = slice(low - int(BITS[0]), high - int(BITS[0]) + 1)
        bands[band] = {
            model: dict(
                score=float(values["score"][0, selected].mean()),
                agreement=float(values["agreement"][0, selected].mean()),
                supported_bits=int(values["supported"][0, selected].sum()),
                changing_bits=int(values["changing"][0, selected].sum()),
                control_supported_bits=values["supported"][1:, selected].sum(axis=1).tolist(),
            )
            for model, values in results.items()
        }
    params = next(r["moving"] for r in study["full"] if r["arm"] == "target")
    return dict(
        midpoint_m=params["x_m"],
        velocity_mps=params["v_mps"],
        bands=bands,
        per_bit={
            model: {k: arr[0].tolist() for k, arr in values.items()}
            for model, values in results.items()
        },
        held_target_m={model: positions[:, 0, i].tolist() for i, model in enumerate(MODELS[:2])},
    )


def fit_axis(lib, t, obs, assignments):
    # The native lookup fits bits 63–37. Score 36–29 only after parameters have been chosen.
    observed = obs[:, :, BITS]
    splits = []
    for i, (seed, folds) in enumerate(zip(SEEDS, assignments, strict=True)):
        study = fit.two_grids(lib, t, folds, obs)
        positions = held_predictions(study, t, folds)
        words = positions.view("<u8")
        results = {}
        for m, model in enumerate(MODELS):
            if model == "free_bit":
                signs = free_signs(observed, folds)
            else:
                signs = 1.0 - 2.0 * ((words[:, :, m, None] >> BITS) & 1)
            results[model] = evaluate(signs, observed, folds)
        if i == 0:
            primary = primary_result(study, positions, results)
        splits.append(
            dict(
                seed=seed,
                supported={
                    model: BITS[(BITS >= 37) & values["supported"][0]].tolist()
                    for model, values in results.items()
                },
                changing=BITS[(BITS >= 37) & results["moving"]["changing"][0]].tolist(),
            )
        )
    supported = set.intersection(*(set(s["supported"]["moving"]) for s in splits))
    changing = set.intersection(*(set(s["changing"]) for s in splits))
    stationary = set.union(*(set(s["supported"]["static"]) for s in splits))
    return dict(
        **primary,
        splits=splits,
        consensus_supported_bits=len(supported),
        consensus_changing_bits=len(changing),
        consensus_moving_only_bits=len(supported - stationary),
        consensus_indices={
            "supported": sorted(supported),
            "changing": sorted(changing),
            "moving_only": sorted(supported - stationary),
        },
    )


def analyze(burst, number, data, *, duration_s=0.2):
    """Evaluate one clock from its already verified, channel-aware, clean paired apertures."""
    slots = np.flatnonzero(data["eligible"])
    times = data["times"][slots]
    obs = data["xy_evidence"]
    if (
        obs.shape != (len(slots), 2, len(fit.ARMS), 64)
        or not np.all(np.isfinite(times) & (times >= 0) & (times < duration_s))
        or not np.all(np.diff(times) > 0)
    ):
        raise ValueError("unexpected X/Y clock evidence or sample times")
    valid = np.isfinite(obs).all(axis=(1, 2, 3))
    meta = dict(
        burst=burst,
        clock=number,
        eligible_frames=int(valid.sum()),
        clean_frames=len(slots),
        minimum_frames=MIN_FRAMES,
        seeds=list(SEEDS),
        bit_indices_lsb0=BITS.tolist(),
        fitted_bit_range_lsb0=list(BANDS["fit"]),
        time_origin_s=duration_s / 2,
        control_placements=["following_symbol", "displaced_342us", "displaced_620us"],
    )
    if len(slots) < MIN_FRAMES:
        return dict(
            **meta,
            status="insufficient_frames",
            axes={},
            reason=f"{len(slots)} clean frames; {MIN_FRAMES} needed for four balanced folds.",
        )
    if valid.sum() < MIN_FRAMES:
        return dict(
            **meta,
            status="incomplete_coverage",
            axes={},
            reason=f"Only {valid.sum()} clean frames have all 128 X/Y tones in band.",
        )
    slots, times, obs = slots[valid], times[valid], obs[valid]
    assignments = [frame_folds(burst, number, slots, seed) for seed in SEEDS]
    t = np.ascontiguousarray(times - duration_s / 2)
    return dict(
        **meta,
        status="analyzed",
        slot=slots.tolist(),
        time_s=times.tolist(),
        folds=[f.tolist() for f in assignments],
        axes={
            axis: fit_axis(native_grid(), t, np.ascontiguousarray(obs[:, j]), assignments)
            for j, axis in enumerate(("X", "Y"))
        },
    )
