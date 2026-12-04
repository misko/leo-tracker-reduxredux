"""Test alternate first-record directory lengths with disjoint carriers on held frames."""

import numpy as np
from scipy.special import softmax

from . import fs05_diagnostics_motion as motion
from . import layout_evidence as markers
from .field_soft import LAYOUT

LENGTHS = np.array([*markers.LENGTHS, 0])  # Zero is the no-layout likelihood.
ALTERNATES = (20, 32, 36, 40)
BITS = np.arange(192)
SHIFTS = 8 * (LENGTHS[:-1] - LAYOUT)
CHANGING = np.concatenate([64 * axis + np.array(sites) for axis, sites in enumerate(motion.SITES)])
PLACEMENTS = ("target", "following", "displaced_342us", "displaced_620us")


def _observations(raw, parity):
    """Use one parity of nominal carriers to propose the opposite parity's address."""
    addresses = SHIFTS[:, None] + BITS
    visible = (addresses >= 0) & (addresses < 192) & (addresses % 2 == parity)
    values = raw[..., addresses.clip(0, 191)] * visible
    sites = SHIFTS[:, None] - 60 + markers.MARKERS
    covered = (sites >= 0) & (sites < 192) & (sites % 2 == parity)
    signs = 1 - 2 * np.asarray(markers.KNOWN[markers.MARKERS], float)
    marker_score = np.log1p(0.76 * raw[..., sites.clip(0, 191)] * covered * signs).sum(-1)
    return values, marker_score


def _estimate(values, responsibilities):
    weights = responsibilities[..., None]
    num = (weights * values).sum(axis=(0, 1))
    denom = 5 + (weights * np.abs(values)).sum(axis=(0, 1))
    exponent = np.arange(57, 63)
    for start in (0, 64, 128):
        num[start + exponent] += 9 * np.array([1, 1, 1, 1, 1, -1])
        denom[start + exponent] += 9
    return np.where(BITS % 64 >= 44, np.clip(num / denom, -0.88, 0.88), 0)


def _posterior(values, marker, prediction):
    ll = marker + np.log1p(values * prediction[..., None, :]).sum(-1)
    return softmax(np.concatenate([ll, np.zeros_like(ll[..., :1])], axis=-1), axis=-1)


def target_choices(soft, folds, prediction):
    """Apply one target-trained fit from the other three random folds at all four placements."""
    raw = np.tanh(np.asarray(soft).mean(axis=1))
    choices = np.full((len(folds), 2), LAYOUT, dtype=int)
    for bank in range(2):
        values, marker = _observations(raw, bank)
        for fold in range(4):
            held = folds == fold
            train = values[~held, 0]
            weights = np.zeros(train.shape[:2])
            weights[:, LENGTHS[:-1] == LAYOUT] = 1
            coeff = _estimate(train, weights)
            for _ in range(4):
                weights = _posterior(train, marker[~held, 0], coeff)[..., :-1]
                coeff = _estimate(train, weights)
            fitted = np.broadcast_to(coeff, (held.sum(), 192)).copy()
            fitted[:, CHANGING] = 0.45 * prediction[held][:, CHANGING]
            post = _posterior(values[held], marker[held], fitted[:, None])
            best = LENGTHS[post.argmax(axis=-1)]
            good = np.isin(best, ALTERNATES) & (post.max(axis=-1) >= 0.70)
            selected = good[:, 0] & ~good[:, 1:].any(axis=1)
            choices[held, 1 - bank] = np.where(selected, best[:, 0], LAYOUT)
    return choices


def held_markers(soft, choices):
    """Check every guard-visible held marker on both readers, including matched wrong placements."""
    count = np.zeros(choices.shape, dtype=int)
    agree = np.zeros((*choices.shape, 4), dtype=bool)
    for parity in range(2):
        bits = markers.MARKERS[parity == markers.MARKERS % 2]
        # Widen before multiplying. D40 is +128 physical carriers relative to D24.
        sites = 8 * (choices[:, parity, None].astype(np.int64) - LAYOUT) - 60 + bits
        values = np.take_along_axis(soft, sites[:, None, None].clip(0, 191), axis=-1)
        visible = (sites >= 0) & (sites < 192) & np.isfinite(values).all(axis=(1, 2))
        right = (values < 0) == markers.KNOWN[bits].astype(bool)
        both = (right & (values != 0)).all(axis=1)
        count[:, parity] = visible.sum(-1)
        agree[:, parity] = (
            (both | ~visible[:, None]).all(-1)
            & (count[:, parity, None] >= 4)
            & (choices[:, parity, None] != LAYOUT)
        )
    return count, agree, agree[:, :, 0] & ~agree[:, :, 1:].any(-1)


def can_score(soft, folds):
    """Apply the frozen FS04 full-nominal-aperture gate before fitting either bank."""
    return (
        len(folds) >= 24
        and np.bincount(np.asarray(folds, dtype=int), minlength=4).min() >= 3
        and bool(np.isfinite(soft).all())
    )


def evaluate(soft, time_s, folds, slots, counters8, *, forecast=None):
    """Track FS04 protected alternate-address witnesses without changing the D24 payload readout."""
    soft = np.asarray(soft)
    time_s, folds, slots, counters8 = map(np.asarray, (time_s, folds, slots, counters8))
    n = len(time_s)
    if (
        soft.shape != (n, 2, 4, 192)
        or any(a.shape != (n,) for a in (folds, slots, counters8))
        or not np.isin(folds, range(4)).all()
        or len(np.unique(slots)) != n
        or len(np.unique(counters8)) != n
    ):
        raise ValueError(
            "Expected two native readers, four placements and unique physical frame slots"
        )
    fold_counts = np.bincount(folds.astype(int), minlength=4)
    result = dict(
        method="fs04-opposite-bank-held-marker-v1",
        status="insufficient_frames",
        native_frames=n,
        scored_frames=0,
        fold_counts=fold_counts.tolist(),
        eligible_slots=[],
        nominated_parities=0,
        testable_parities=0,
        matching_by_placement=dict.fromkeys(PLACEMENTS, 0),
        by_directory={},
        witnesses=[],
    )
    if n < 24 or fold_counts.min() < 3:
        return result
    if not np.isfinite(soft).all():
        return dict(result, status="incomplete_nominal_aperture")
    if forecast is None:
        joint = soft.reshape(n, 2, 4, 3, 64)[:, 0]
        forecast = motion.held_forecast(time_s, folds, np.ascontiguousarray(joint, dtype=float))
    forecast = np.asarray(forecast)
    if forecast.shape != (n, 4, 3, 64):
        raise ValueError(
            "Expected matched random-held forecasts for all three axes and four placements"
        )
    choices = target_choices(soft, folds, forecast[:, 0].reshape(n, 192))
    count, matching, passes = held_markers(soft, choices)
    nominated = choices != LAYOUT
    testable = nominated & (count >= 4)
    by_directory = {}
    for directory in ALTERNATES:
        chosen = choices == directory
        by_directory[str(directory)] = dict(
            nominated_parities=int(chosen.sum()),
            testable_parities=int((chosen & testable).sum()),
            witnessed_parities=int((chosen & passes).sum()),
            matching_by_placement=dict(
                zip(PLACEMENTS, matching[chosen].sum(0).tolist(), strict=True)
            ),
        )
    return dict(
        result,
        status="scored",
        scored_frames=n,
        eligible_slots=slots.tolist(),
        nominated_parities=int(nominated.sum()),
        testable_parities=int(testable.sum()),
        matching_by_placement=dict(zip(PLACEMENTS, matching.sum((0, 1)).tolist(), strict=True)),
        by_directory=by_directory,
        witnesses=[
            dict(
                slot=int(slots[i]),
                counter8=int(counters8[i]),
                parity=int(p),
                directory_bytes=int(choices[i, p]),
                marker_signs=int(count[i, p]),
            )
            for i, p in np.argwhere(passes)
        ],
    )
