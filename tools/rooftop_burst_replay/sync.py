"""Blindly acquire frame clocks, then refine held-out starts at eighth-sample resolution."""

import sys
from pathlib import Path

import numpy as np

from . import linear_carrier

STUDY = Path(__file__).resolve().parents[2] / "reports" / "2026_11_29_rooftop_fine_doppler"
sys.path.insert(0, str(STUDY))
from fine_sync_fractional import (  # noqa: E402
    ARM_SPECS,
    HALF_WIDTH,
    TRIM,
    UPSAMPLE,
    maximum,
    powers,
)
from fit_clock import DELAYS, RATE, SPS, TICK, inputs  # noqa: E402
from wide_clock import clocks, preambles, wide  # noqa: E402


def slot_grid(samples, period, length):
    """Assign track-relative ticks, including unseeded arrivals at either end of the array."""
    t = np.asarray(samples)
    local = np.rint((t - t[0]) / period).astype(int)
    origin = np.median(t - local * period)
    first = int(np.ceil(-origin / period))
    stop = int(np.ceil((length - origin) / period))
    return np.arange(stop - first), local - first


def _frequency_scores(iq, starts, templates, frequencies):
    n = np.arange(len(templates[0]))
    rotation = np.exp(-2j * np.pi * n[:, None] * frequencies / RATE).astype("complex64")
    total = sum(
        abs(inputs(iq, starts + TRIM + lag, ref) @ rotation)
        for lag, ref in zip((0, SPS), templates, strict=True)
    )
    return total.max(axis=1)


def fit_constant(iq, starts, templates, seed_cfo):
    """Optimize both preambles on the training opportunities over a local 250 Hz grid."""
    frequencies = seed_cfo + linear_carrier.MID_OFFSETS
    frequencies = frequencies[abs(frequencies) <= wide.DEFAULT_CFO_HZ]
    scores = _frequency_scores(iq, starts, templates, frequencies)
    return int(frequencies[np.argmax(scores.mean(axis=0))])


def measure(iq, predicted, lag, templates, cfo, offset):
    """Evaluate three adjacent timing hypotheses, reversing displaced controls at an edge."""
    phase = np.exp(-2j * np.pi * np.arange(len(templates[0])) * cfo / RATE)

    def project(data):
        return (data * phase).sum(axis=-1, keepdims=True)

    for shift in dict.fromkeys((offset, -offset)):
        times = predicted + shift * UPSAMPLE + np.arange(-1, 2)
        first = times.min() // UPSAMPLE + TRIM - HALF_WIDTH
        last = times.max() // UPSAMPLE + TRIM + lag + len(templates[1]) + HALF_WIDTH
        if first >= 0 and last <= len(iq):
            values = powers(iq, times, lag, templates, project)
            return maximum(times, np.array([cfo]), values)
    return None


def _fit_training(iq, templates, ticks, seed_ticks, samples, seeds, training, *, chronological):
    seed_mask = training[seed_ticks]
    reference_time = len(iq) / (2 * RATE)
    fit = dict(training_seeds=int(seed_mask.sum()))
    if not chronological:
        fit["reference_time_s"] = reference_time
    if fit["training_seeds"] < 2:
        return dict(fit, status="insufficient training seeds"), None
    period, origin = np.polyfit(seed_ticks[seed_mask], samples[seed_mask], 1)
    fit.update(period_samples=float(period), origin_samples=float(origin))
    if abs(period - TICK) > 5:
        return dict(fit, status="training clock exceeds period tolerance"), None
    expected = origin + period * ticks
    rounded = np.rint(expected).astype(int)
    usable = (
        training
        & (rounded + TRIM + DELAYS.min() >= 0)
        & (rounded + TRIM + DELAYS.max() + SPS + len(templates[1]) <= len(iq))
    )
    starts = rounded[usable]
    if not len(starts):
        return dict(fit, status="no complete training preambles"), None
    seed = int(np.median([seeds[k]["cfo_hz"] for k in seed_ticks[seed_mask]]))
    if chronological:
        mid = fit_constant(iq, starts, templates, seed)
    else:
        frequencies = linear_carrier.frequency_grid(seed, reference_time)
        scores = _frequency_scores(iq, starts, templates, frequencies)
        mid, slope = linear_carrier.fit_line(
            scores,
            starts / RATE - reference_time,
            frequencies,
            seed,
            reference_time,
            wide.DEFAULT_CFO_HZ,
        )
        fit["slope_hz_s"] = slope
    fit.update(status="fitted", training_slots=len(starts), cfo_hz=mid)
    return fit, np.rint(UPSAMPLE * expected).astype(int)


def refine_track(
    iq,
    samples,
    clock,
    by_sample,
    templates,
    *,
    burst_key="in-memory",
    clock_number=1,
    chronological=False,
):
    ticks, seed_ticks = slot_grid(samples, clock["period_samples"], len(iq))
    seeds = {int(k): by_sample[s] for k, s in zip(seed_ticks, samples, strict=True)}
    membership = (
        ticks * linear_carrier.FOLD_COUNT // len(ticks)
        if chronological
        else linear_carrier.frame_folds(len(ticks), burst_key, clock_number)
    )
    slots = [
        dict(
            slot=int(t),
            predicted_sample=None,
            seed=seeds.get(t),
            target=None,
            controls={},
        )
        for t in ticks
    ]
    if not chronological:
        for row, fold_id in zip(slots, membership, strict=True):
            row["fold"] = int(fold_id)
    folds = []
    fit_inputs = (iq, templates, ticks, seed_ticks, np.asarray(samples), seeds)
    for fold in range(linear_carrier.FOLD_COUNT):
        training = membership != fold
        fit, eighths = _fit_training(*fit_inputs, training, chronological=chronological)
        folds.append(dict(fit, fold=fold))
        if eighths is None:
            continue
        for t in ticks[~training]:
            predicted = int(eighths[t])
            row = slots[t]
            row["predicted_sample"] = predicted / UPSAMPLE
            cfo = fit["cfo_hz"]
            if not chronological:
                seconds = row["predicted_sample"] / RATE - fit["reference_time_s"]
                cfo = round(cfo + fit["slope_hz_s"] * seconds)
            for name, (offset, lag) in ARM_SPECS.items():
                score = measure(iq, predicted, lag, templates, cfo, offset)
                if name == "target":
                    row[name] = score
                elif score is not None:
                    row["controls"][name] = score
    # The full-window fit describes the observation; the gates above use only held-out predictions.
    track = dict(seed_count=len(samples), clock=clock, slots=slots, folds=folds)
    if not chronological:
        track["full_window_fit"], _ = _fit_training(
            *fit_inputs, np.ones(len(ticks), dtype=bool), chronological=False
        )
    return track


def _acquire(iq, source, diagnostics):
    if source["sample_rate_hz"] != RATE or not np.iscomplexobj(iq) or iq.ndim != 1:
        raise ValueError("expected one native 60 MS/s complex IQ stream")
    details = None
    if diagnostics:
        details = {arm: dict(best_coarse=None, coarse_peaks=0) for arm in ("target", "wrong_lag")}
        details["gates"] = dict(
            coarse_min_each=wide.COARSE_MIN_EACH,
            coarse_min_sum=wide.COARSE_MIN_SUM,
            refined_min_each=wide.REFINED_MIN_EACH,
            refined_min_sum=wide.REFINED_MIN_SUM,
            search_max_abs_cfo_hz=wide.DEFAULT_CFO_HZ,
            coarse_cfo_step_hz=wide.DIRECT_STEP_HZ,
            target_lag_samples=SPS,
            wrong_lag_samples=ARM_SPECS["wrong_lag"][1],
        )
        details["clock"] = {}
    seeds, wrong = preambles(iq, source["center_hz"], diagnostics=details)
    groups = clocks(seeds, diagnostics=details["clock"] if details is not None else None)
    if details is not None:
        details["target"]["refined_pairs"] = len(seeds)
        details["wrong_lag"]["refined_pairs"] = len(wrong)
        assigned = sum(len(samples) for samples, _ in groups)
        details["clock"].update(
            coherent_clocks=len(groups),
            assigned_seeds=assigned,
            unassigned_seeds=len(seeds) - assigned,
        )
    return seeds, wrong, groups, details


def acquisition_diagnostics(iq, source):
    """Audit the blind search on existing IQ without re-running payload or held-out timing."""
    return _acquire(iq, source, True)[3]


def recover(iq, source, *, diagnostics=False, chronological=False):
    """Run blind acquisition directly on native complex IQ. Source is its verified receipt."""
    seeds, wrong, groups, details = _acquire(iq, source, diagnostics)
    by_sample = {r["sample_index"]: r for r in seeds}
    arc = wide.aperture(RATE, source["center_hz"], 1_325_000_000, 56_000_000, None, None)
    templates = [
        t / np.linalg.norm(t)
        for t in wide.sync_templates(wide.axis_model("X")[1], arc.center_bin, arc.width)
    ]
    burst_key = Path(source.get("path", "")).name or source.get("manifest_sha256", "in-memory")
    tracks = [
        refine_track(
            iq,
            samples,
            clock,
            by_sample,
            templates,
            burst_key=burst_key,
            clock_number=i,
            chronological=chronological,
        )
        for i, (samples, clock) in enumerate(groups, 1)
    ]
    result = dict(seed_count=len(seeds), seed_wrong_spacing_count=len(wrong), tracks=tracks)
    if not chronological:
        result["holdout"] = dict(
            method=linear_carrier.METHOD,
            fold_count=linear_carrier.FOLD_COUNT,
            seed=linear_carrier.FOLD_SEED,
            burst_key=burst_key,
        )
    if details is not None:
        result["acquisition"] = details
    return result
