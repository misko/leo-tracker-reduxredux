"""Random-fold, dual-reader signed RF evidence at the window sizes qualified on FS04."""

import hashlib
from functools import lru_cache

import numpy as np

FOLD_SEED = "FS04-four-directions-20261204-v1"
PRIOR_WIDTHS = (50, 100, 200, 400, 500)
SHORT_WIDTHS = (150, 200, 250)
LONG_WIDTHS = (300, 350, 400)
MIN_TRAIN = 18
MIN_INNER = 3
HELD_FLOOR = 0.55


@lru_cache(maxsize=32)
def _millisecond_folds(recording):
    def key(ms):
        return hashlib.sha256(f"{FOLD_SEED}/frame/{recording}/{ms}".encode()).digest()

    labels = np.empty(1000, np.int8)
    labels[sorted(range(1000), key=key)] = np.arange(1000) % 4
    return labels


def receiver_folds(recording, relative_counter8):
    """Physical receiver milliseconds have the same random fold on all clocks and tunings."""
    offsets = np.asarray(relative_counter8, dtype=np.int64)
    ms = offsets // 480_000
    if np.any((ms < 0) | (ms >= 1000)):
        raise ValueError("Frame is outside the one-second science interval")
    return _millisecond_folds(recording)[ms]


def fit_scope(soft, fold, *, held_soft=None):
    """Select signs on three folds; a held frame must corroborate its sign on both phase readers."""
    if soft.ndim != 4 or soft.shape[1:3] != (2, 4) or fold.shape != (len(soft),):
        raise ValueError("Expected four placements on both phase readers and physical frame folds")
    finite = np.isfinite(soft).all((1, 2))
    observed = np.where(finite[:, None, None], soft, 0).astype(np.float64, copy=False)
    sums = np.stack([observed[fold == k].sum(0) for k in range(4)])
    counts = np.stack([finite[fold == k].sum(0) for k in range(4)])
    if held_soft is not None:
        if held_soft.shape != soft.shape:
            raise ValueError("Held readout and nominal training grid differ")
        finite = np.isfinite(held_soft).all((1, 2))
        observed = np.where(finite[:, None, None], held_soft, 0)
    out = np.zeros((len(soft), 4, soft.shape[-1]), np.int8)
    for held in range(4):
        test = fold == held
        if not test.any():
            continue
        training = [k for k in range(4) if k != held]
        total = sums[training].sum(0)
        sign = np.sign(total)
        valid = (sign[0] == sign[1]) & (sign[0] != 0) & (counts[training].sum(0) >= MIN_TRAIN)
        for inner in training:
            inner_sign = np.sign(total - sums[inner])
            merit = inner_sign * sums[inner] / np.maximum(counts[inner], 1)
            # Each placement competes against every other placement, with ties abstaining.
            winners = merit == merit.max(axis=1, keepdims=True)
            unique = winners.sum(axis=1, keepdims=True) == 1
            valid &= ((inner_sign == sign) & winners & unique & (merit > 0)).all(0)
            valid &= counts[inner] >= MIN_INNER
        corroborated = (sign * observed[test] >= HELD_FLOOR).all(1)
        out[test] = np.where(valid & corroborated & finite[test, None], sign[0], 0)
    return out


def edges(width_ms, overlap=50):
    """Complete windows ending at the science boundary, with fractional-millisecond hops."""
    width = width_ms * 4
    hop = width * (100 - overlap) // 100
    if not 0 < hop <= width <= 4000:
        raise ValueError("Invalid one-second window width or overlap")
    end = 4000 - width
    return [(s / 4000, (s + width) / 4000) for s in sorted({*range(0, end + 1, hop), end})]


def proposals(soft, time, fold, *, held_soft=None):
    """Return cumulative and strict raw signs on XYZ bits 48:64, target and all three controls."""
    time, fold = np.asarray(time), np.asarray(fold)
    if (
        soft.shape != (len(time), 2, 4, 192)
        or fold.shape != time.shape
        or not np.isin(fold, range(4)).all()
        or not ((time >= 0) & (time < 1)).all()
    ):
        raise ValueError("Expected one-second D24 XYZ measurements on four random physical folds")
    high = soft.reshape(len(time), 2, 4, 3, 64)[..., 48:].reshape(len(time), 2, 4, 48)
    held_options = {}
    if held_soft is not None:
        if held_soft.shape != soft.shape:
            raise ValueError("Held observations must share the nominal physical frame grid")
        held_options["held_soft"] = held_soft.reshape(len(time), 2, 4, 3, 64)[..., 48:].reshape(
            len(time), 2, 4, 48
        )
    full = fit_scope(high, fold, **held_options)
    cache = {}

    def scope(lo, hi):
        if (lo, hi) not in cache:
            rows = np.flatnonzero((lo <= time) & (time < hi))
            votes = None
            if len(rows) > MIN_TRAIN:
                options = {key: value[rows] for key, value in held_options.items()}
                votes = fit_scope(high[rows], fold[rows], **options)
            cache[lo, hi] = rows, votes
        return cache[lo, hi]

    canonical = full.copy()
    prior_pos, prior_neg = np.zeros_like(full), np.zeros_like(full)
    any_pos, any_neg = full > 0, full < 0
    for width in PRIOR_WIDTHS:
        pos, neg = np.zeros_like(full, bool), np.zeros_like(full, bool)
        for shifted in (False, True):
            for start in range(width // 2 if shifted else 0, 1000, width):
                if shifted and start + width > 1000:
                    continue
                rows, signs = scope(start / 1000, min(1000, start + width) / 1000)
                if signs is None:
                    continue
                pos[rows] |= signs > 0
                neg[rows] |= signs < 0
                if width == 200 and not shifted:
                    top = full[rows]
                    canonical[rows] = np.where(top * signs < 0, 0, np.where(top != 0, top, signs))
        any_pos |= pos
        any_neg |= neg
        if width != 200:
            prior_pos += pos
            prior_neg += neg
    prior = (prior_pos >= 2).astype(np.int8) - (prior_neg >= 2)
    prior = np.where(canonical != 0, canonical, np.where(any_pos & any_neg, 0, prior))

    def bank(widths):
        pos, neg = np.zeros_like(full, bool), np.zeros_like(full, bool)
        for width in widths:
            for lo, hi in edges(width):
                rows, signs = scope(lo, hi)
                if signs is not None:
                    pos[rows] |= signs > 0
                    neg[rows] |= signs < 0
        return pos, neg

    sp, sn = bank(SHORT_WIDTHS)
    lp, ln = bank(LONG_WIDTHS)
    conflict = (sp | lp | (full > 0)) & (sn | ln | (full < 0))
    positive, negative = sp & lp, sn & ln
    strict = np.where(conflict, 0, positive.astype(np.int8) - negative)
    extension = np.where(
        conflict, 0, ((full > 0) | positive).astype(np.int8) - ((full < 0) | negative)
    )
    return np.where(prior != 0, prior, extension), strict
