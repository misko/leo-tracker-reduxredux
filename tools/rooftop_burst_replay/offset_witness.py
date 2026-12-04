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


def target_choices(soft, folds, prediction, *, posteriors=None):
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
            if posteriors is not None:
                posteriors[held, 1 - bank] = post
            best = LENGTHS[post.argmax(axis=-1)]
            good = np.isin(best, ALTERNATES) & (post.max(axis=-1) >= 0.70)
            selected = good[:, 0] & ~good[:, 1:].any(axis=1)
            choices[held, 1 - bank] = np.where(selected, best[:, 0], LAYOUT)
    return choices


def held_markers(soft, choices, *, evidence=None):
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
        if evidence is not None:
            # Each mask uses the original record-relative marker index. A tied zero
            # never matches either sign. Intersect visibility across both readers and
            # all four placements exactly as the production decision does.
            bit_weight = np.left_shift(np.int64(1), bits)
            matches = right & (values != 0) & visible[:, None, None]
            evidence.append(
                (
                    visible @ bit_weight,
                    matches.astype(np.int64) @ bit_weight,
                )
            )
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


def _audit_scores(soft, posteriors, choices, passes, frames):
    alternate_indices = np.flatnonzero(np.isin(LENGTHS, ALTERNATES))
    target = posteriors[:, :, 0]
    candidate_indices = alternate_indices[target[..., alternate_indices].argmax(axis=-1)]
    candidates = LENGTHS[candidate_indices]
    evidence = []
    held_markers(soft, candidates, evidence=evidence)
    ranking = np.argsort(-posteriors, axis=-1, kind="stable")
    nominal_index = int(np.flatnonzero(LENGTHS == LAYOUT)[0])
    for i, row in enumerate(frames):
        for parity in range(2):
            visible, matches = evidence[parity]
            rank = ranking[i, parity]
            scores = posteriors[i, parity]
            pair = scores[np.arange(4)[:, None], rank[:, :2]]
            directory = int(choices[i, parity])
            winner = LENGTHS[rank[:, 0]]
            strong = np.isin(winner, ALTERNATES) & (pair[:, 0] >= 0.70)
            masks = matches[i].tolist()
            matched = [int(a & b).bit_count() for a, b in zip(*masks, strict=True)]
            count = int(visible[i]).bit_count()
            if not strong[0]:
                reason = (
                    "alternate_below_threshold"
                    if winner[0] in ALTERNATES
                    else "target_prefers_other_layout"
                )
            elif strong[1:].any():
                reason = "nomination_control_veto"
            elif count < 4:
                reason = "insufficient_held_markers"
            elif matched[0] < count:
                reason = "held_marker_mismatch"
            elif count in matched[1:]:
                reason = "held_marker_control_veto"
            else:
                reason = "witnessed"
            row["banks"].append(
                dict(
                    held_parity=parity,
                    nominating_parity=1 - parity,
                    directory_bytes=directory,
                    witnessed=bool(passes[i, parity]),
                    candidate_bytes=int(candidates[i, parity]),
                    reason=reason,
                    best_bytes=winner.tolist(),
                    best_score=pair[:, 0].tolist(),
                    runner_up_bytes=LENGTHS[rank[:, 1]].tolist(),
                    runner_up_score=pair[:, 1].tolist(),
                    no_layout_score=scores[:, -1].tolist(),
                    nominal_score=scores[:, nominal_index].tolist(),
                    candidate_score=scores[:, candidate_indices[i, parity]].tolist(),
                    marker_visible_mask=hex(int(visible[i])),
                    marker_visible=count,
                    marker_reader_match_masks=[[hex(bits) for bits in reader] for reader in masks],
                    marker_matched=matched,
                    marker_disagreed=[count - m for m in matched],
                )
            )
        row["witnessed_directories"] = sorted(set(choices[i, passes[i]].tolist()))
        row["conflicting_witnesses"] = len(row["witnessed_directories"]) > 1


def evaluate(soft, time_s, folds, slots, counters8, *, forecast=None, audit=None):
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
    if audit is not None:
        audit.update(
            placements=list(PLACEMENTS),
            readers=["joint-129", "sss-17"],
            candidate_rule="highest target alternate even when not nominated",
            no_layout_bytes=0,
            nominal_bytes=LAYOUT,
            marker_mask_index=(
                "hex integer in original known record marker index (LSB 0); "
                "only markers on the nominal 192-carrier aperture participate"
            ),
            marker_offsets=markers.MARKERS.tolist(),
            marker_known_ones=markers.KNOWN[markers.MARKERS].astype(int).tolist(),
            status="insufficient_frames",
            frames=[
                dict(slot=int(s), counter8=int(c), fold=int(f), banks=[])
                for s, c, f in zip(slots, counters8, folds, strict=True)
            ],
        )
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
        if audit is not None:
            audit["status"] = "incomplete_nominal_aperture"
        return dict(result, status="incomplete_nominal_aperture")
    if forecast is None:
        joint = soft.reshape(n, 2, 4, 3, 64)[:, 0]
        forecast = motion.held_forecast(time_s, folds, np.ascontiguousarray(joint, dtype=float))
    forecast = np.asarray(forecast)
    if forecast.shape != (n, 4, 3, 64):
        raise ValueError(
            "Expected matched random-held forecasts for all three axes and four placements"
        )
    posteriors = np.empty((n, 2, 4, len(LENGTHS))) if audit is not None else None
    choices = target_choices(soft, folds, forecast[:, 0].reshape(n, 192), posteriors=posteriors)
    count, matching, passes = held_markers(soft, choices)
    if audit is not None:
        _audit_scores(soft, posteriors, choices, passes, audit["frames"])
        audit["status"] = "scored"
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
