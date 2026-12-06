"""ADAPTID01 supporting phase measurements for the narrow-band D24 reader."""

import numpy as np

ALGORITHM = "ADAPTID01"
SCHEMA = "leo.adaptid01-dwell/v1"
BITS = np.arange(15)
FOLDS = 4
EPSILON = 1e-12


def receipt(status, reason=None):
    row = {"algorithm": ALGORITHM, "schema": SCHEMA, "status": status}
    if reason is not None:
        row["reason"] = reason
    return row


def unit(z):
    """Zero marks a missing orientation, which contributes no bit or marker vote."""
    magnitude = np.abs(z)
    return np.divide(z, magnitude, out=np.zeros_like(z), where=magnitude > EPSILON)


def degrees(z):
    if abs(z) <= EPSILON:
        return None
    return round(float(np.angle(z, deg=True)), 4)


def observed(pool, spectrum, shift=0):
    start = 24 * 8
    pn = pool.nd.pn15()[(21465 + ((start + np.arange(26)) ^ 7)) % 32767]
    carriers = pool.nd.DATA[228 + start + shift : 228 + start + shift + 26]
    columns = np.searchsorted(pool.PHYSICAL_BINS, carriers)
    if np.any(columns >= len(pool.PHYSICAL_BINS)) or not np.array_equal(
        pool.PHYSICAL_BINS[columns], carriers
    ):
        raise ValueError("incomplete D24 carrier map")
    return spectrum[:, columns] * (1 - 2 * pn.astype(int))


def training_word(trial, book):
    """Equal-weight production codebook likelihood on the three training folds."""
    gram = (trial.conj().T @ trial).real.astype("float32")
    scores = np.einsum("ij,ij->i", book @ gram, book)
    maximum = scores.max()
    winners = np.flatnonzero(scores == maximum)
    return int(winners[0]) if len(winners) == 1 else None


def counts(matches, valid):
    return {"agree": int(np.count_nonzero(matches & valid)), "total": int(valid.sum())}


def phase_metrics(orientation, ids, held_markers, measured, fold, targets, labelled):
    aligned = ids * orientation.conj()[:, None]
    valid = abs(aligned.real) > EPSILON
    signs = aligned.real < 0
    eligible = valid & labelled[:, None]
    matches = signs == targets
    pooled_valid = np.zeros((FOLDS, len(BITS)), bool)
    pooled_match = np.zeros_like(pooled_valid)
    for k in range(FOLDS):
        rows = fold == k
        projection = np.where(eligible[rows], aligned[rows].real, 0).sum(axis=0)
        pooled_valid[k] = eligible[rows].any(axis=0) & (abs(projection) > EPSILON)
        pooled_match[k] = (projection < 0) == targets[rows][0]
    aligned_markers = held_markers * orientation.conj()[:, None]
    marker_valid = abs(aligned_markers.real) > EPSILON
    metrics = {
        "id": counts(matches, eligible),
        "measured_id": counts(matches, eligible & measured[:, None]),
        "markers": counts(aligned_markers.real > 0, marker_valid),
        "measured_markers": counts(aligned_markers.real > 0, marker_valid & measured[:, None]),
        "pooled_id": counts(pooled_match, pooled_valid),
    }
    bits = []
    for b in BITS:
        bit_valid = eligible[:, b]
        direct = bit_valid & measured
        bits.append(
            dict(
                **counts(matches[:, b], bit_valid),
                ones=int(np.count_nonzero(signs[:, b] & bit_valid)),
                measured_agree=int(np.count_nonzero(matches[:, b] & direct)),
                measured_total=int(direct.sum()),
                folds_agree=int(np.count_nonzero(pooled_match[:, b] & pooled_valid[:, b])),
                folds_total=int(pooled_valid[:, b].sum()),
            )
        )
    return metrics, bits, aligned, aligned_markers


def common_reference(per_frame, fold):
    references = np.empty_like(per_frame)
    means = []
    for k in range(FOLDS):
        training = per_frame[fold != k]
        valid = abs(training) > EPSILON
        average = training[valid].mean() if valid.any() else 0j
        references[fold == k] = unit(np.asarray(average))
        means.append(average)
    return references, means


def coherent_checks(ids, markers, phasors, weights, permutation):
    """Fit each random half independently; exclude the target slot from its reference."""
    checks = []
    for name, split in zip(("a", "b"), np.split(permutation, [len(permutation) // 2]), strict=True):
        refs = unit(phasors[split].sum() - phasors[split])
        data = (ids[split] * refs.conj()[:, None]).real
        reserved = (markers[split] * refs.conj()[:, None]).real
        for method, w in (("equal", np.ones(len(split))), ("sync", weights[split])):
            projections = w @ data
            checks.append(
                dict(
                    subset=name,
                    weighting=method,
                    word_low15=int((projections < 0) @ (1 << BITS))
                    if np.all(abs(projections) > EPSILON)
                    else None,
                    held_correct=int(np.count_nonzero(w @ reserved > 0)),
                )
            )
    return checks


def passing_word(checks):
    number = checks[0]["word_low15"]
    if all(c["word_low15"] == number and c["held_correct"] == 4 for c in checks):
        return number
    return None


def placements(spectra):
    primary, wrong, displaced, null = spectra
    return (
        ("correct", primary, 0),
        *((f"shift_{s:+d}", primary, s) for s in (-2, -1, 1, 2)),
        ("wrong_slot", wrong, 0),
        ("wrong_time", displaced, 0),
        ("phase_null", null, 0),
    )


def random_frame_folds(n, seed):
    order = np.random.default_rng(seed).permutation(n)
    fold = np.empty(n, int)
    fold[order] = np.arange(n) % FOLDS
    return order, fold


def supporting_evidence(pool, spectra, times, offsets, measured, quality, seed, production_fits):
    """Compare the two phase references on matched, randomly interleaved held frames."""
    n = len(times)
    if n < 16 or np.count_nonzero(measured) < 8:
        return receipt("unavailable", "requires sixteen slots and eight measured starts")
    if not all(np.isfinite(v).all() for v in (*spectra, times, offsets, quality)):
        raise ValueError("nonfinite decoder measurements")
    order, fold = random_frame_folds(n, seed)
    weights = np.maximum(quality - 0.30, 0) ** 2
    controls = {}
    passing_controls = []
    evidence = receipt("scored")
    evidence.update(
        random_split_seed=seed,
        number_of_folds=FOLDS,
        observed_mask=0x7FFF,
        layout_bytes=24,
        anchor_marker_indices=pool.TRAIN.tolist(),
        reserved_marker_indices=pool.HELD.tolist(),
        local_cfo_search_hz={"half_width": 75000, "step": 25000},
    )
    for name, spectrum, shift in placements(spectra):
        obs = observed(pool, spectrum, shift)
        ids = obs[:, 11:26]
        markers = obs[:, pool.HELD] * pool.MARKER_SIGNS[pool.HELD]
        anchors = obs[:, pool.TRAIN] @ pool.MARKER_SIGNS[pool.TRAIN]
        slot_ref = unit(anchors)
        dwell_ref, means = common_reference(slot_ref, fold)
        checks = coherent_checks(ids, markers, slot_ref, weights, order)
        references = {"same_frame": slot_ref, "shared_phase": dwell_ref}
        if name != "correct":
            control = {"coherent_checks": checks, "production_checks": production_fits[name]}
            for method, ref in references.items():
                signs = markers * ref.conj()[:, None]
                control[method] = counts(signs.real > 0, abs(signs.real) > EPSILON)
            controls[name] = control
            if passing_word(checks) is not None:
                passing_controls.append(name)
            continue

        trial = obs[:, np.r_[pool.TRAIN, 11:26]]
        words = [training_word(trial[fold != k], pool.signs_book()) for k in range(FOLDS)]
        evidence.update(
            phase_ledger(
                ids,
                markers,
                anchors,
                references,
                fold,
                means,
                words,
                times,
                offsets,
                measured,
                quality,
            )
        )
        evidence["coherent_checks"] = checks
    evidence["controls"] = controls
    evidence["coherent_qualified_controls"] = passing_controls
    evidence["coherent_candidate_low15"] = (
        None if passing_controls else passing_word(evidence["coherent_checks"])
    )
    return evidence


def phase_ledger(
    ids, markers, anchors, references, fold, means, words, times, offsets, measured, quality
):
    """Record the same two phase readouts against genuinely out-of-fold training words."""
    n = len(fold)
    targets = np.zeros((n, len(BITS)), bool)
    labelled = np.zeros(n, bool)
    evidence = {"folds": []}
    for k, (word, mean) in enumerate(zip(words, means, strict=True)):
        test = fold == k
        if word is not None:
            targets[test] = (word >> BITS) & 1
            labelled[test] = True
        evidence["folds"].append(
            dict(
                fold=k,
                slots=int(test.sum()),
                training_slots=int((~test).sum()),
                train_word_low15=word,
                phase_deg=degrees(mean),
                resultant=float(abs(mean)),
            )
        )
    evidence["frames"] = [
        dict(
            slot=i,
            sample_offset=float(times[i]),
            measured=bool(measured[i]),
            fold=int(fold[i]),
            track_cfo_hz=float(offsets[i]),
            preamble_quality=float(quality[i]),
            marker_sum_magnitude=round(float(abs(anchors[i])), 7),
            marker_phase_deg=degrees(anchors[i]),
            bit_magnitudes=np.round(abs(ids[i]), 7).tolist(),
        )
        for i in range(n)
    ]
    evidence["metrics"] = {}
    evidence["bits"] = [{"bit": int(b)} for b in BITS]
    for method, ref in references.items():
        metrics, bit_results, aligned, aligned_markers = phase_metrics(
            ref, ids, markers, measured, fold, targets, labelled
        )
        evidence["metrics"][method] = metrics
        for bit, result in zip(evidence["bits"], bit_results, strict=True):
            bit[method] = result
        for frame, bit_values, marker_values in zip(
            evidence["frames"], aligned, aligned_markers, strict=True
        ):
            frame[method + "_deg"] = [degrees(v) for v in bit_values]
            frame[method + "_reserved_deg"] = [degrees(v) for v in marker_values]
    return evidence
