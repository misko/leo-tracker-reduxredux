"""Score empirical alternate velocities for all three measured ECEF coordinate pairs."""

from pathlib import Path

import numpy as np

from . import fullsamp06_joint as joint
from . import fullsamp06_seed as seed
from . import fullsamp06_symmetric as symmetric
from . import fullsamp07 as draft
from . import fullsamp07_pairs as pairs

PRIOR_PATH = Path(__file__).with_name("fullsamp07_xyz_velocity_marginals.json")
FAMILIES = ("XY", "XZ", "YZ", "prefix", "alt_XY", "alt_XZ", "alt_YZ")


def _state_vector(data):
    return data[:2].reshape(6)


def _pack(pv):
    return np.stack((pv[:3], pv[3:], joint.acceleration(pv[:3], pv[3:])))


def _winner(scores, eligible):
    valid = np.flatnonzero(eligible & np.isfinite(scores))
    return int(valid[np.argmax(scores[valid])]) if len(valid) else -1


def _scores(states, axes):
    valid = np.isfinite(states).all(axis=(1, 2))
    scores = np.full(len(states), -np.inf)
    if np.any(valid):
        scores[valid] = symmetric.fine_scores(
            states[valid, 0], states[valid, 1], axes, pairs.JOINT_SCORE_STEP_M
        )
    return scores


def _bases(time, soft, outer):
    """Generate original shell-search anchors before the final small-step polish."""
    axes = seed._axes(time, soft)
    # The released outer seed uses fit_pair's float64 input. Its inner incumbent
    # and alternate use _axes' float32 reader mean.
    search = [joint.Axis(time, a.obs.astype("f8")) for a in axes] if outer else axes
    pools = [joint.axis_pool(a, j) if np.any(a.obs) else np.empty((0, 2))
             for j, a in enumerate(search)]
    originals = np.full((4, 3, 3), np.nan)
    for i, order in enumerate(pairs.ORDERS):
        first, second, _ = order
        if len(pools[first]) and len(pools[second]):
            bank = pairs.pair_bank(pools, order)
            found = joint.search_arm(bank, search, 1.0, order=order)
            if found is not None:
                originals[i] = _pack(found[0])
    return originals, axes, search


def _anchor_indices(states, axes):
    primary = np.isfinite(states).all(axis=(1, 2))
    scores = _scores(states, axes)
    best = _winner(scores, primary & (np.arange(4) < 3))
    if best < 0 and primary[3]:
        best = 3
    return np.array([j if primary[j] else best for j in range(3)])


def _local_bank(pools, order, incumbent):
    """Complete the unmeasured component around its incumbent position, as in 06."""
    first, second, missing = order
    p = incumbent[missing]
    if abs(p) < 1:
        return np.empty((0, 6))
    radial = np.dot(incumbent[:3], incumbent[3:]) / p
    extras = []
    for a, va in pools[first]:
        for b, vb in pools[second]:
            tangent = -(a * va + b * vb) / p
            for v in (incumbent[missing + 3], tangent, tangent + radial):
                state = incumbent.copy()
                state[[first, second, first + 3, second + 3, missing + 3]] = a, b, va, vb, v
                extras.append(state)
    result = np.asarray(extras).reshape(-1, 6)
    return result[np.isfinite(joint.orbit_prior(result))]


def _alternates(time, soft, axes, originals, anchor_indices):
    candidates = np.full((3, 3, 3), np.nan)
    cache = {}
    for i, (order, idx) in enumerate(zip(pairs.ORDERS, anchor_indices)):
        if idx < 0:
            continue
        anchor = originals[idx]
        pv = _state_vector(anchor)
        pools = [None] * 3
        for axis in order[:2]:
            key = (idx, axis)
            if key not in cache:
                cache[key] = seed._axis_seeds(
                    time, soft[:, 0, 0, axis], pv, axes[axis], axis, anchor[2, axis], PRIOR_PATH
                ) if np.any(axes[axis].obs) else np.empty((0, 2))
            pools[axis] = cache[key]
        first, second, _ = order
        if len(pools[first]) and len(pools[second]):
            bank = np.concatenate((pairs.pair_bank(pools, order), _local_bank(pools, order, pv)))
            found = joint.search_arm(bank, axes, 1.0, order=order)
            if found is not None:
                candidates[i] = _pack(found[0])
    return candidates


def fit(recording, centered_t, receiver_ms, soft, pair_states=None, prefix_state=None):
    """Fit one outer-training fold. Cached incumbents must use these same training rows.

    Return all seven candidates in FAMILIES order, eligibility and provenance. Only
    the target reader enters trajectory searches. Inner selection sees the controls
    of outer-training frames, using FULLSAMP06's two positive-gain requirements.
    """
    t = np.asarray(centered_t, dtype="f8")
    millis = np.asarray(receiver_ms)
    soft = np.asarray(soft, dtype="f4")
    if t.ndim != 1 or millis.shape != t.shape or soft.shape != (len(t), 2, 4, 3, 64):
        raise ValueError("Expected centered training seconds, receiver milliseconds, two readers and four placements")
    if not np.all(np.isfinite(t)) or np.any(abs(t) > 0.5) or np.any(np.diff(t) <= 0) or not np.isfinite(soft).all():
        raise ValueError("Expected ascending finite times and clean training measurements")
    if millis.dtype.kind not in "iu" or not np.array_equal(millis, np.rint((t + 0.5) * 480_000_000).astype("i8") // 480_000):
        raise ValueError("Receiver millisecond labels disagree with physical training times")
    original, axes, final_axes = _bases(t, soft, outer=True)
    if pair_states is None and prefix_state is None:
        # Production obtains the same polished pair states as pairs.fit, reusing
        # each pair's unpolished incumbent for the alternate velocity search.
        protected = np.full((4, 3, 3), np.nan)
        for i in range(3):
            if np.isfinite(original[i]).all():
                protected[i] = symmetric.refine(original[i], final_axes, draft.OFFSETS, draft.STEPS_M)
        # The prefix can neither win nor anchor a family while a primary pair
        # exists. Compute it on training observations only when it can be used.
        if not np.isfinite(protected[:3]).any():
            target = np.stack([axis.obs for axis in axes], axis=1)
            prefix = symmetric.fit(t, target, draft.OFFSETS, draft.STEPS_M)
            if prefix is not None:
                protected[3] = prefix
    else:
        if np.shape(pair_states) != (3, 3, 3) or np.shape(prefix_state) != (3, 3):
            raise ValueError("Expected three primary pair states and one prefix state")
        protected = np.concatenate((np.asarray(pair_states, dtype=float), np.asarray(prefix_state)[None]))
    states = np.full((7, 3, 3), np.nan)
    states[:4] = protected
    if not np.array_equal(np.isfinite(original[:3]), np.isfinite(protected[:3])):
        raise ValueError("Cached pair states do not share training-fold seed availability")
    original[3] = protected[3]
    anchor_index = _anchor_indices(original, final_axes)
    alternative = _alternates(t, soft, axes, original, anchor_index)
    inner = seed.inner_holdout(recording, millis)
    inner_anchor = np.full(3, -1)
    inner_delta = np.full((3, 2), np.nan)
    outer_delta = np.full((3, 2), np.nan)
    reasons = np.full(3, "sparse_inner", dtype="U26")
    if inner.sum() >= 4 and (~inner).sum() >= 12:
        ti, si = t[~inner], soft[~inner]
        inner_original, inner_axes, _ = _bases(ti, si, outer=False)
        if not np.isfinite(inner_original[:3]).any():
            target = np.clip(si[:, :, 0].mean(axis=1, dtype=np.float32), -1, 1)
            inner_prefix = symmetric.fit(ti, target, draft.OFFSETS, draft.STEPS_M)
            if inner_prefix is not None:
                inner_original[3] = inner_prefix
        inner_anchor = _anchor_indices(inner_original, inner_axes)
        inner_alt = _alternates(ti, si, inner_axes, inner_original, inner_anchor)
        for i, idx in enumerate(inner_anchor):
            if idx < 0 or not np.isfinite(inner_alt[i]).all():
                reasons[i] = "inner_missing_anchor" if idx < 0 else "inner_missing_alternate"
                continue
            inner_delta[i] = seed._scores(_state_vector(inner_alt[i]), t[inner], soft[inner]) - seed._scores(
                _state_vector(inner_original[idx]), t[inner], soft[inner])
            reasons[i] = "inner_kept_incumbent"
    for i, idx in enumerate(anchor_index):
        if idx < 0 or not np.isfinite(alternative[i]).all():
            reasons[i] = "outer_missing_anchor" if idx < 0 else "outer_missing_alternate"
            continue
        outer_delta[i] = seed._scores(_state_vector(alternative[i]), t, soft) - seed._scores(
            _state_vector(original[idx]), t, soft)
        states[4 + i] = symmetric.refine(alternative[i], final_axes, draft.OFFSETS, draft.STEPS_M)
        if np.all(inner_delta[i] > 0):
            reasons[i] = "alternate" if np.all(outer_delta[i] > 0) else "outer_kept_incumbent"
    raw_scores = _scores(states, final_axes)
    eligible = np.isfinite(raw_scores)
    eligible[3] &= not np.any(eligible[:3])
    eligible[4:] &= reasons == "alternate"
    strict = eligible.copy()
    strict[3] = False
    strict[4:] &= (inner_anchor != 3) & (anchor_index != 3)
    return dict(states=states, winner=_winner(raw_scores, eligible), strict_winner=_winner(raw_scores, strict),
                raw_scores=raw_scores, eligible=eligible, inner_delta=inner_delta, outer_delta=outer_delta,
                anchor_index=anchor_index, inner_anchor_index=inner_anchor, reason=reasons)
