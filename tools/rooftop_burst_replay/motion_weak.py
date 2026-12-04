"""Paired random-fold motion fits with extra clock-guided payload observations."""

import numpy as np

from tools.rooftop_burst_replay import motion_candidate as candidate
from tools.rooftop_burst_replay import xy_motion
from tools.rooftop_burst_replay.orbit_feasibility import summarize_folds

SCHEMA = "leo.rooftop-weak-motion-clock/v1"


def extended_folds(burst, number, slots, strict_result):
    """Balance extra slots across folds without moving a previously held strict frame."""
    old_slots = np.asarray(strict_result.get("slot", ()), dtype=int)
    established = strict_result.get("status") == "analyzed"
    assignments = []
    for split, seed in enumerate(xy_motion.SEEDS):
        groups = xy_motion.frame_folds(burst, number, slots, seed)
        if established:
            common, new_idx, old_idx = np.intersect1d(slots, old_slots, return_indices=True)
            if len(common):
                groups[new_idx] = np.asarray(strict_result["folds"][split])[old_idx]
                extra = np.flatnonzero(~np.isin(slots, common))
                counts = np.bincount(groups[new_idx], minlength=xy_motion.FOLDS)
                # The rank permutation comes from the same whole-frame grouping function.
                ranks = xy_motion.frame_folds(
                    burst, number, slots[extra], seed, groups=max(1, len(extra))
                )
                for idx in extra[np.argsort(ranks)]:
                    chosen = int(np.argmin(counts))
                    groups[idx] = chosen
                    counts[chosen] += 1
        assignments.append(groups)
    return np.stack(assignments)


def enough(mask, folds):
    return mask.sum() >= xy_motion.MIN_FRAMES and all(
        len(np.unique(groups[mask])) == xy_motion.FOLDS for groups in folds
    )


def weak_training(
    strict_result,
    expanded_data,
    expanded_observations,
    strict_slots,
    *,
    burst,
    number,
    envelope=None,
    weak_weights=None,
):
    """Compare strong-only and expanded training on three identical held RF subsets.

    Weak weights apply only to training. The same original SSS-17 held scores
    evaluate all comparisons. A matched strict clock's folds and four physical
    placements are preserved. Weights are fixed evidence weights, not probabilities.
    """
    obs = expanded_observations
    eligible = np.flatnonzero(expanded_data["eligible"])
    slots = np.asarray(obs["slot"], dtype=int)
    positions = np.searchsorted(eligible, slots)
    if np.any(positions >= len(eligible)) or not np.array_equal(eligible[positions], slots):
        raise ValueError("weak observations must be a subset of the matched four-arm slots")
    if not np.all(np.diff(slots) > 0):
        raise ValueError("weak observations must keep unique ordered slot labels")
    times = np.asarray(obs["time_s"])
    if not np.array_equal(np.asarray(expanded_data["times"])[slots], times):
        raise ValueError("weak and original measurements use different frame times")
    bounded = np.stack([obs["fields"][a] for a in ("x", "y")], axis=1)
    original = np.asarray(expanded_data["xy_evidence"])[positions]
    if bounded.shape != original.shape or bounded.shape != (len(slots), 2, 4, 64):
        raise ValueError("both arms need the same complete 64-bit coordinate axes")
    valid = np.isfinite(original).all(axis=(1, 2, 3)) & np.isfinite(bounded).all(axis=(1, 2, 3))
    # Adding frame starts to the nonoverlap planner can change a displacement at the
    # edge. Retain common strong rows only where both controls are physically identical.
    strict_slots = np.asarray(strict_slots, dtype=int)
    strict = np.isin(slots, strict_slots)
    if strict_result["status"] == "analyzed":
        previous = np.asarray(strict_result["slot"], dtype=int)
        valid &= ~strict | np.isin(slots, previous)
        _, ei, si = np.intersect1d(slots, previous, return_indices=True)
        shifts = np.asarray(obs["displacements"])[ei]
        same = np.all(shifts == np.asarray(strict_result["control_displacements"])[si], axis=1)
        same &= times[ei] == np.asarray(strict_result["time_s"])[si]
        valid[ei] &= same
    slots, times, bounded, original, strict = (
        a[valid] for a in (slots, times, bounded, original, strict)
    )
    extra = ~strict
    result = dict(
        schema=SCHEMA,
        burst=burst,
        clock=number,
        slot=slots.tolist(),
        time_s=times.tolist(),
        strict_slots=slots[strict].tolist(),
        weak_slots=slots[extra].tolist(),
        seeds=list(xy_motion.SEEDS),
        placements=list(candidate.ARMS),
        bit_indices_lsb0=list(range(64)),
        axes={},
        geometry={},
        eligible_frames=len(slots),
    )
    if not extra.any():
        return dict(result, status="no_additional_frames")
    folds = extended_folds(burst, number, slots, strict_result)
    result["folds"] = folds.tolist()
    all_rows = np.ones(len(slots), dtype=bool)
    if not enough(all_rows, folds):
        return dict(result, status="insufficient_frames")
    weights = np.ones(len(slots))
    if weak_weights is None:
        weights[extra] = 0.5
        result["weight_source"] = "fixed_weak_half_weight"
    else:
        supplied = np.asarray(weak_weights, dtype=float)
        if supplied.shape != np.shape(expanded_data["eligible"]):
            raise ValueError("preamble weights must be indexed by physical slot")
        weights[extra] = supplied[slots[extra]]
        result["weight_source"] = "per_slot_preamble_relative_weight"
    if not np.all(np.isfinite(weights) & (weights > 0) & (weights <= 1)):
        raise ValueError("expected positive weak training weights up to one")
    result.update(status="analyzed", training_weights=weights.tolist(), axes={a: {} for a in "XY"})
    scaled = bounded * weights[:, None, None, None]
    for method, train_mask in (("strict_training", strict), ("expanded_training", all_rows)):
        if not enough(train_mask, folds):
            for a in "XY":
                result["axes"][a][method] = dict(status="insufficient_training_frames")
            continue
        fitted, choices = candidate.fit_geometry(
            times[train_mask], scaled[train_mask], folds[:, train_mask], envelope
        )
        result["geometry"][method] = dict(
            decisions=choices,
            target=summarize_folds(
                [choice for choice in choices if choice["placement"] == "target"]
            ),
        )
        for i, a in enumerate("XY"):
            votes, winners = candidate.held_votes(times, scaled[:, i], folds, fitted[i], train_mask)
            metrics = dict(status="analyzed", velocity_mps=float(np.median(winners[0, :, 0, 1])))
            metrics["geometry_screened_velocity_mps"] = (
                metrics["velocity_mps"]
                if result["geometry"][method]["target"]["all_folds_feasible"]
                else None
            )
            for label, mask in (
                ("strict_held", strict),
                ("expanded_held", all_rows),
                ("weak_held", extra),
            ):
                metrics[label] = (
                    dict(
                        status="analyzed",
                        **candidate.scored(votes[:, mask], original[mask, i], folds[:, mask]),
                    )
                    if enough(mask, folds)
                    else dict(status="insufficient_held_frames")
                )
            if method == "expanded_training":
                metrics["primary_vote"] = votes[0, :, 0].tolist()
            result["axes"][a][method] = metrics
    return result
