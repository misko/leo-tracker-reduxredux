"""Random-held polynomial arrival prediction and fractional preamble validation."""

from functools import lru_cache

import numpy as np
from scipy.signal import fftconvolve

from . import preamble_peak, sync, xy_motion
from .payload import HALF_WIDTH


def fit(t, y, order, midpoint):
    if len(t) < max(8, order + 2) or np.ptp(t) < 0.015:
        return None
    design = np.vander(t - midpoint, N=order + 1, increasing=True)
    return np.linalg.lstsq(design, y, rcond=None)[0]


@lru_cache(maxsize=8)
def kernel(phase):
    offsets = np.arange(-HALF_WIDTH, HALF_WIDTH + 1)
    window = np.sinc(phase / 8 - offsets) * np.kaiser(len(offsets), 8)
    return window / window.sum()


def interpolate(iq, eighths, length):
    starts, phases = np.divmod(eighths, 8)
    out = np.empty((len(starts), length), dtype=np.complex128)
    for phase in np.unique(phases):
        where = np.flatnonzero(phases == phase)
        for begin in range(0, len(where), 128):
            rows = where[begin : begin + 128]
            if not phase:
                out[rows] = iq[starts[rows, None] + np.arange(length)]
                continue
            window = np.arange(-HALF_WIDTH, length + HALF_WIDTH)
            data = iq[starts[rows, None] + window].astype(np.complex128)
            out[rows] = fftconvolve(data, kernel(phase)[None, ::-1], mode="valid", axes=-1)
    return out


def score(iq, predicted, cfos, templates, offset, lag):
    """Batch the production three-eighth gate, including its opposite-direction edge rule."""
    first = (predicted - 1) // 8 + sync.TRIM - HALF_WIDTH
    last = (predicted + 1) // 8 + sync.TRIM + lag + len(templates[1]) + HALF_WIDTH
    forward = (first + offset >= 0) & (last + offset <= len(iq))
    reverse = (first - offset >= 0) & (last - offset <= len(iq))
    ok = forward | reverse
    best = np.full(len(predicted), np.nan)
    passed = np.zeros(len(predicted), bool)
    for begin in range(0, len(ok), 192):
        rows = np.flatnonzero(ok[begin : begin + 192]) + begin
        if not len(rows):
            continue
        base = predicted[rows] + 8 * np.where(forward[rows], offset, -offset)
        ticks = base[:, None] + np.arange(-1, 2)
        rot = np.exp((-2j * np.pi / sync.RATE) * cfos[rows, None] * np.arange(len(templates[0])))
        powers = []
        for d, ref in zip((0, lag), templates, strict=True):
            values = interpolate(iq, ticks.ravel() + 8 * (sync.TRIM + d), len(ref))
            values /= np.maximum(np.linalg.norm(values, axis=1, keepdims=True), 1e-20)
            values = values.reshape(len(rows), 3, -1)
            powers.append(abs(np.sum(values * ref.conj() * rot[:, None], axis=2)))
        pss, sss = powers
        index = np.argmax(pss + sss, axis=1)
        i = np.arange(len(rows))
        best[rows] = ticks[i, index] / 8
        passed[rows] = (
            (pss[i, index] >= 0.25) & (sss[i, index] >= 0.25) & ((pss + sss)[i, index] >= 0.70)
        )
    return best, passed


def anchors(iq, slots, templates):
    offsets = preamble_peak.FREQUENCY_OFFSETS_HZ
    rotations = {}
    peaks = np.full(len(slots), np.nan)
    for i, slot in enumerate(slots):
        seed = slot["seed"]
        if not seed:
            continue
        cfo = seed["cfo_hz"]
        freq = cfo + offsets
        if cfo not in rotations:
            rotations[cfo] = np.exp(
                -2j * np.pi * np.outer(np.arange(len(templates[0])), freq) / sync.RATE
            ).astype("complex64")
        peak = preamble_peak.observe(
            iq, seed["sample_index"], 0, sync.SPS, templates, freq, rotations[cfo]
        )
        if peak and peak["strict"] and not peak["edge"]:
            peaks[i] = peak["start_sample"]
    return peaks


def gates(iq, track, templates, *, orders=(("linear", 1), ("quad", 2))):
    slots = track["slots"]
    n = len(slots)
    k = np.arange(n)
    target = [s["target"] for s in slots]
    cfo = np.array([s["cfo_hz"] if s else np.nan for s in target])
    base = np.array([s["sample_index"] if s and s["accepted"] else np.nan for s in target])
    groups = np.array([s["fold"] for s in slots])
    peaks = anchors(iq, slots, templates)
    output = dict(slot=k, base_start=base, cfo=cfo, sync_fold=groups, anchor_start=peaks)
    stats = {}
    for label, order in orders:
        predicted = np.full(n, np.nan)
        interpolation = np.zeros(n, bool)
        for fold in range(4):
            train = (groups != fold) & np.isfinite(peaks)
            hold = (groups == fold) & np.isfinite(cfo)
            coefficients = fit(k[train] / 750, peaks[train] - k[train] * sync.TICK, order, 0.5)
            if coefficients is None:
                continue
            correction = np.polynomial.polynomial.polyval(k[hold] / 750 - 0.5, coefficients)
            predicted[hold] = np.rint(8 * (k[hold] * sync.TICK + correction))
            interpolation[hold] = (k[hold] >= min(k[train])) & (k[hold] <= max(k[train]))
        use = np.isfinite(predicted)
        output[label + "_predicted_eighths"] = predicted
        stats[label + "_tested"] = int(use.sum())
        for arm, (offset, lag) in sync.ARM_SPECS.items():
            start, ok = score(iq, predicted[use].astype(np.int64), cfo[use], templates, offset, lag)
            passed = np.zeros(n, bool)
            passed[use] = ok
            stats[label + "_" + arm] = int(ok.sum())
            output[label + "_" + arm] = passed
            if arm == "target":
                result = np.full(n, np.nan)
                result[use] = np.where(ok, start, np.nan)
                output[label + "_start"] = result
        output[label + "_interpolated"] = interpolation
    return output, stats


def stable_folds(ident, number, n, original):
    universe = np.arange(n)
    labels = np.stack(
        [xy_motion.frame_folds(ident, number, universe, seed) for seed in xy_motion.SEEDS]
    )
    if original:
        labels[:, np.asarray(original["slot"], dtype=int)] = np.asarray(
            original["folds"], dtype=int
        )
    return labels
