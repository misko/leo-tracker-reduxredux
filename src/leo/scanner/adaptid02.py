"""Four-fold, out-of-sample word and marker evidence for a narrow D24 observation."""

import numpy as np

from leo.scanner.adaptid01 import (
    BITS,
    EPSILON,
    FOLDS,
    common_reference,
    counts,
    observed,
    phase_ledger,
    placements,
    random_frame_folds,
    training_word,
    unit,
)

ALGORITHM = "ADAPTID02"
SCHEMA = "leo.adaptid02-dwell/v1"
SCHEME = "random_frame_4fold"
OTHER_BITS = 1 - np.eye(len(BITS))


def receipt(status, reason=None):
    result = {"algorithm": ALGORITHM, "schema": SCHEMA, "status": status}
    if reason is not None:
        result["reason"] = reason
    return result


def held_projections(anchors, ids, markers, word):
    """Project each target against the markers and *other* predicted signs in its frame."""
    signs = 1 - 2 * ((word >> BITS) & 1)
    signed = ids * signs
    # An explicit zero on the diagonal keeps the target out even at large dynamic range.
    refs = unit(anchors[:, None] + signed @ OTHER_BITS)
    marker_ref = unit(anchors + signed.sum(axis=1))
    return (signed * refs.conj()).real, (markers * marker_ref[:, None].conj()).real


def placement_gate(pool, obs, fold, weights, *, coherent=False):
    anchors = obs[:, pool.TRAIN] @ pool.MARKER_SIGNS[pool.TRAIN]
    ids = obs[:, 11:26]
    markers = obs[:, pool.HELD] * pool.MARKER_SIGNS[pool.HELD]
    trial = obs[:, np.r_[pool.TRAIN, 11:26]]
    book = None if coherent else pool.signs_book()
    methods = {}
    predictions = []
    reasons = []
    for method, w in weights.items():
        folds = []
        id_sum = np.zeros(len(BITS))
        marker_sum = np.zeros(len(pool.HELD))
        for k in range(FOLDS):
            held = fold == k
            train = ~held
            train_weight, held_weight = w[train].sum(), w[held].sum()
            if coherent:
                reference = unit(unit(anchors[train]).sum())
                fit = w[train] @ (ids[train] * reference.conj()).real
                word = int((fit < 0) @ (1 << BITS)) if np.all(abs(fit) > EPSILON) else None
            elif train_weight > EPSILON:
                word = training_word(trial[train] * np.sqrt(w[train, None]), book)
            else:
                word = None
            predictions.append(word)
            row = dict(
                fold=k,
                training_slots=int(train.sum()),
                held_slots=int(held.sum()),
                training_weight=float(train_weight),
                held_weight=float(held_weight),
                train_word_low15=word,
                id_projection=None,
                marker_projection=None,
            )
            if word is not None and held_weight > EPSILON:
                if coherent:
                    signs = 1 - 2 * ((word >> BITS) & 1)
                    id_values = (ids[held] * reference.conj()).real * signs
                    marker_values = (markers[held] * reference.conj()).real
                else:
                    id_values, marker_values = held_projections(
                        anchors[held], ids[held], markers[held], word
                    )
                id_projection = w[held] @ id_values
                marker_projection = w[held] @ marker_values
                row.update(
                    id_projection=id_projection.tolist(),
                    marker_projection=marker_projection.tolist(),
                )
                id_sum += id_projection
                marker_sum += marker_projection
            folds.append(row)
        supported_bits = int((id_sum > EPSILON).sum())
        supported_markers = int((marker_sum > EPSILON).sum())
        if any(f["held_weight"] <= EPSILON for f in folds):
            reasons.append(f"{method}: a held fold has zero weight")
        if supported_bits != len(BITS):
            reasons.append(f"{method}: {supported_bits}/15 held ID signs supported")
        if supported_markers != len(pool.HELD):
            reasons.append(f"{method}: {supported_markers}/4 reserved marker signs supported")
        methods[method] = dict(
            folds=folds,
            id_projection=id_sum.tolist(),
            marker_projection=marker_sum.tolist(),
            supported_bits=supported_bits,
            supported_markers=supported_markers,
        )
    if None in predictions or len(set(predictions)) != 1:
        reasons.append("training words tied, unavailable or disagree across folds or weights")
    return dict(word_low15=None if reasons else predictions[0], reasons=reasons, weightings=methods)


def evaluate(pool, spectra, times, offsets, measured, quality, seed, *, include_phase=False):
    """Fit every placement afresh, holding out the same complete frames for all methods."""
    n = len(times)
    result = dict(algorithm=ALGORITHM, status="abstain", number_low15=None, id_mask=0)
    if n < 16 or np.count_nonzero(measured) < 8:
        reason = "requires sixteen slots and eight measured starts"
        result["reason"] = reason
        if include_phase:
            result["adaptid02"] = receipt("unavailable", reason)
        return result
    if not all(
        len(a) == n and np.isfinite(a).all() for a in (*spectra, times, offsets, measured, quality)
    ):
        raise ValueError("invalid or nonfinite ADAPTID02 measurements")
    _, fold = random_frame_folds(n, seed)
    weights = {"equal": np.ones(n), "sync": np.maximum(quality - 0.30, 0) ** 2}
    gates = {}
    observations = {}
    for name, spectrum, shift in placements(spectra):
        obs = observed(pool, spectrum, shift)
        gates[name] = placement_gate(pool, obs, fold, weights)
        if include_phase:
            observations[name] = obs
    primary = gates.pop("correct")
    controls = [name for name, gate in gates.items() if gate["word_low15"] is not None]
    reasons = list(primary["reasons"])
    if controls:
        reasons.append("a freely fitted control qualifies")
    result.update(
        frame_holdout=dict(
            scheme=SCHEME,
            seed=int(seed),
            fold_by_slot=fold.tolist(),
            fold_sizes=np.bincount(fold, minlength=FOLDS).tolist(),
            primary=primary,
            controls=gates,
        ),
        reasons=reasons,
        qualified_controls=controls,
    )
    if not reasons:
        result.update(
            number_low15=primary["word_low15"], status="conditional_low15", id_mask=0x7FFF
        )
    if include_phase:
        try:
            result["adaptid02"] = diagnostics(
                pool, observations, primary, fold, weights, times, offsets, measured, quality, seed
            )
        except Exception as exc:
            # This readout provides per-bit context independently of the complete-word gate.
            result["adaptid02"] = receipt("error", f"{type(exc).__name__}: {exc}")
    return result


def diagnostics(
    pool, observations, primary, fold, weights, times, offsets, measured, quality, seed
):
    evidence = receipt("scored")
    evidence.update(
        random_split_seed=int(seed),
        number_of_folds=FOLDS,
        holdout_scheme=SCHEME,
        observed_mask=0x7FFF,
        layout_bytes=24,
        anchor_marker_indices=pool.TRAIN.tolist(),
        reserved_marker_indices=pool.HELD.tolist(),
        local_cfo_search_hz={"half_width": 75000, "step": 25000},
        controls={},
    )
    words = [row["train_word_low15"] for row in primary["weightings"]["equal"]["folds"]]
    vetoes = []
    for name, obs in observations.items():
        markers = obs[:, pool.HELD] * pool.MARKER_SIGNS[pool.HELD]
        anchors = obs[:, pool.TRAIN] @ pool.MARKER_SIGNS[pool.TRAIN]
        per_frame = unit(anchors)
        shared, means = common_reference(per_frame, fold)
        refs = {"same_frame": per_frame, "shared_phase": shared}
        coherent = placement_gate(pool, obs, fold, weights, coherent=True)
        if name == "correct":
            evidence.update(
                phase_ledger(
                    obs[:, 11:26],
                    markers,
                    anchors,
                    refs,
                    fold,
                    means,
                    words,
                    times,
                    offsets,
                    measured,
                    quality,
                )
            )
            evidence["coherent_checks"] = coherent
        else:
            if coherent["word_low15"] is not None:
                vetoes.append(name)
            control = {"coherent_checks": coherent}
            for method, ref in refs.items():
                projection = (markers * ref.conj()[:, None]).real
                control[method] = counts(projection > 0, abs(projection) > EPSILON)
            evidence["controls"][name] = control
    evidence["coherent_qualified_controls"] = vetoes
    evidence["coherent_candidate_low15"] = (
        None if vetoes else evidence["coherent_checks"]["word_low15"]
    )
    return evidence
