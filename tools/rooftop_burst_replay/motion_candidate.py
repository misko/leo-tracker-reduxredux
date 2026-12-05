"""Random-frame comparison of the joint-preamble receiver against FULLSAMP01.

The RF readout and motion predictions are distinct observations. Every held
prediction is formed using training frames from the same placement only.
"""

from functools import partial

import numpy as np

from tools.rooftop_burst_replay import (
    channel_reference,
    curved_motion,
    fine_motion,
    grammar_motion,
    layout_evidence,
    layout_grammar,
    layout_id,
    layout_signature,
    parity_modulation,
    shoulder_z,
    velocity_prior,
    xy_motion,
)
from tools.rooftop_burst_replay.field_soft import record_soft
from tools.rooftop_burst_replay.fine_motion import neighborhood_vote
from tools.rooftop_burst_replay.payload import fields

METHOD = "joint-preamble-bounded-motion-v1"
SCHEMA = "leo.rooftop-joint-motion-clock/v1"
CURVED_PATH_BITS = tuple(range(20, 37))
ARMS = ("target", "following_symbol", "displaced_342us", "displaced_620us")
WIDTH = {"id": 16, "x": 64, "y": 64, "z": 64}


def read_observations(
    reader,
    track,
    data,
    collect_layouts=False,
    shoulder_rows=None,
    signature_rows=None,
    *,
    collect_fullsamp03=False,
    collect_fullsamp04=False,
):
    """Return bounded per-tone evidence for matched, clean, nonoverlapping apertures.

    The input controls are planned by the same clock reader as the SSS-17
    measurements. Validate the extra PSS aperture before touching the IQ.
    An unavailable tone is NaN and each field is ordered LSB first.
    """
    slots = np.flatnonzero(data["eligible"])
    shifts = np.asarray(data["control_shifts"])
    if shifts.shape != (len(slots), 2):
        raise ValueError("expected two matched displacements for each eligible slot")
    measurements = {key: [] for key in WIDTH}
    kept = []
    layouts = {}
    modulation = {}
    prefix_following = {"x": [], "y": []}
    fullsamp03_rows = []
    short_z = []
    bounded_secondary = []
    lo, hi = channel_reference.FRACTIONAL_APERTURE
    for index, slot in enumerate(slots):
        if not np.isfinite(shifts[index]).all():
            continue
        event = track["slots"][slot]["target"]
        start, cfo = event["sample_index"], event["cfo_hz"]
        placements = start + np.r_[0, shifts[index]]
        if np.any(placements + lo < 0) or np.any(placements + hi >= len(reader.samples)):
            continue
        lower = np.searchsorted(reader.rails, np.ceil(placements + lo))
        upper = np.searchsorted(reader.rails, np.floor(placements + hi), side="right")
        if np.any(upper != lower):
            continue
        mask = reader.arc.covered(fields.DATA, cfo)
        if shoulder_rows is None and signature_rows is None and not collect_fullsamp03:
            products = [
                channel_reference.products(reader.samples, pos, cfo, reader.arc)
                for pos in placements
            ]
        else:
            grids = [
                channel_reference.grids(reader.samples, pos, cfo, reader.arc) for pos in placements
            ]
            products = [channel_reference.masked_products(grid, mask) for grid in grids]
            if shoulder_rows is not None or signature_rows is not None:
                wide = shoulder_z.wide_products(reader.arc, grids, cfo)
            if signature_rows is not None:
                signature_rows.append(
                    dict(
                        slot=int(slot),
                        sample_index=float(start),
                        cfo_hz=float(cfo),
                        control_offsets_samples=shifts[index].astype(int).tolist(),
                        resources=layout_signature.bounded_resources(wide[-1]),
                        sss_resources=layout_signature.bounded_resources(
                            shoulder_z.placement_products(grids, wide[2], wide[3], "sss-17")
                        ),
                    )
                )
            if shoulder_rows is not None:
                row = shoulder_z.measure(
                    reader.arc, grids, start, cfo, shifts[index], int(slot), wide_view=wide
                )
                if row is not None:
                    shoulder_rows.append(row)
        four = np.stack((*products[0], products[1][0], products[2][0]))
        if collect_fullsamp03:
            # Reuse the same three guarded FFTs, without estimating another phase.
            short = [channel_reference.masked_products(grid, mask, "sss-17") for grid in grids]
            native = np.stack((*short[0], short[1][0], short[2][0]))
            common = record_soft(native, mask, bounded=False)
            if collect_fullsamp04:
                bounded = record_soft(native, mask)
                short_z.append(bounded["z"])
                bounded_secondary.append(np.stack([bounded[a] for a in "xyz"], axis=1))
            following = []
            for value, bounded in ((native[1], False), (four[1], True)):
                word = record_soft(
                    value * layout_evidence.FOLLOWING_CORRECTION, mask, bounded=bounded
                )
                following.append(np.stack([word[a] for a in "xy"]))
            fullsamp03_rows.append((four[0], mask, np.stack([common[a] for a in "xy"]), *following))
        if signature_rows is not None:
            corrected = four.copy()
            corrected[1] *= layout_evidence.FOLLOWING_CORRECTION
            signature_rows[-1]["grammar"] = layout_grammar.project(corrected, mask)
            signature_rows[-1]["id_by_length"] = layout_id.signed(corrected, mask)
            guarded_sss = shoulder_z.placement_products(grids, grids[0][-1], mask, "sss-17")
            signature_rows[-1]["grammar_sss_x"] = grammar_motion.read(guarded_sss)
        to_read = four
        if collect_layouts:
            modulation[int(slot)] = parity_modulation.assess(*products, mask)
            layouts[int(slot)] = layout_evidence.assess(four, mask)
            to_read = np.vstack((four, four[1] * layout_evidence.FOLLOWING_CORRECTION))
        for key, values in record_soft(to_read, mask, bounded=True).items():
            measurements[key].append(values[:4])
            if collect_layouts and key in prefix_following:
                prefix_following[key].append(values[4])
        kept.append(index)
    kept = np.array(kept, dtype=int)
    retained = slots[kept]
    secondary = np.asarray(bounded_secondary, dtype=np.float32).reshape(-1, 4, 3, 64)
    return dict(
        **({"fullsamp03_rows": fullsamp03_rows} if collect_fullsamp03 else {}),
        **(
            {
                "short_z": np.asarray(short_z).reshape(len(kept), 4, 64),
                "bounded_secondary": secondary[:, 0],
                "bounded_secondary_placements": secondary,
            }
            if collect_fullsamp04
            else {}
        ),
        **(
            dict(
                layout_results=layouts,
                modulation_results=modulation,
                prefix_following={
                    axis: np.asarray(rows).reshape(len(kept), 64)
                    for axis, rows in prefix_following.items()
                },
            )
            if collect_layouts
            else {}
        ),
        slot=retained,
        time_s=np.asarray(data["times"])[retained],
        displacements=shifts[kept].astype(int),
        fields={
            key: np.asarray(measurements[key]).reshape(len(kept), 4, width)
            for key, width in WIDTH.items()
        },
    )


def local_alternate(search, train, arm, high_seed, learned):
    """Independent upper-fraction basin and local fit, using only training rows."""
    x, v = velocity_prior.local_basin(search, train, arm, high_seed, learned)
    return velocity_prior.fit_fold(
        x, v, search.t[train], search.obs[train, arm], velocity_prior.score_bits(x)
    )


def training_lines(times, obs, folds, axis, *, with_alternatives=False, midpoint_s=0.1):
    """Fit the existing FULLSAMP01 prior objective to each training complement."""
    search = velocity_prior.Search(times - midpoint_s, obs, axis, velocity_prior.PRIOR_PATH)
    lines = np.empty((len(folds), xy_motion.FOLDS, len(ARMS), 2))
    alternatives = {}
    for split, groups in enumerate(np.ascontiguousarray(folds, dtype=np.int32)):
        seeds = search.high_seeds(groups)
        for fold in range(xy_motion.FOLDS):
            held = groups == fold
            for arm in range(len(ARMS)):
                learned = search.fit(held, arm, np.ptp(times), seeds[fold, arm])
                lines[split, fold, arm] = learned[1]
                if with_alternatives:
                    train = np.ascontiguousarray(np.flatnonzero(~held), dtype=np.int32)
                    alternatives[split, fold, arm] = partial(
                        local_alternate, search, train, arm, seeds[fold, arm], learned
                    )
    return (lines, alternatives) if with_alternatives else lines


def vote_centers(record):
    """Read the fold- and placement-specific unweighted coarse position/velocity lines."""
    return np.stack(
        [
            np.stack(
                [
                    record["axes"][a][field]
                    for field in ("vote_center_midpoint_m", "vote_center_velocity_mps")
                ],
                axis=-1,
            )
            for a in "XY"
        ]
    )


def scored(predicted, observed, folds):
    hard = np.sign(predicted)
    evaluations = [
        xy_motion.evaluate(model, observed, groups)
        for model, groups in zip(hard, folds, strict=True)
    ]
    supported = np.logical_and.reduce([ev["supported"] for ev in evaluations])
    changing = np.logical_and.reduce([ev["changing"] for ev in evaluations])
    agreement = np.mean([ev["agreement"] for ev in evaluations], axis=0)
    margin = np.minimum.reduce([ev["weakest_fold_margin"] for ev in evaluations])
    return dict(
        supported_count=int(supported[0].sum()),
        changing_count=int(changing[0].sum()),
        supported_indices=np.flatnonzero(supported[0]).tolist(),
        changing_indices=np.flatnonzero(changing[0]).tolist(),
        control_supported_indices=[np.flatnonzero(row).tolist() for row in supported[1:]],
        control_changing_indices=[np.flatnonzero(row).tolist() for row in changing[1:]],
        held_agreement_by_bit=agreement[0].tolist(),
        control_held_agreement_by_bit=agreement[1:].tolist(),
        weakest_fold_margin_by_bit=margin[0].tolist(),
        primary_exact64=int(((hard[0, :, 0] * observed[:, 0]) > 0).all(axis=-1).sum()),
    )


def masks_hex(mask):
    return [packed[::-1].tobytes().hex() for packed in np.packbits(mask, axis=1, bitorder="little")]


def held_votes(time, obs_train, folds, lines, training_mask, *, midpoint_s=0.1):
    """Evaluate all held rows, including when training is restricted to stronger rows."""
    centered = time - midpoint_s
    votes = np.empty((len(folds), *obs_train.shape))
    winners = np.empty_like(lines)
    for split, groups in enumerate(folds):
        for fold in range(xy_motion.FOLDS):
            held = groups == fold
            train = ~held & training_mask
            for arm in range(len(ARMS)):
                vote, winner = neighborhood_vote(
                    *lines[split, fold, arm], centered[train], obs_train[train, arm], centered[held]
                )
                votes[split, held, arm] = vote
                winners[split, fold, arm] = winner
    return votes, winners


def corroborated_signs(votes, indices, original, obs):
    supported = np.zeros(64, dtype=bool)
    supported[indices] = True
    target = np.sign(votes[:, :, 0])
    agreement = (target == target[0]).all(axis=0)
    mask = supported & agreement & (target[0] * original[:, 0] > 0) & (target[0] * obs[:, 0] > 0)
    return masks_hex(mask), masks_hex(mask & (target[0] < 0))


def state_summary(states, t, folds, measured, local_velocity):
    """Score the final training paths against held SSS-17 measurements at each frame."""
    span = float(np.ptp(states[..., 1]))
    x, v = np.median(states[0, :, :2], axis=0)
    contrasts = []
    for split, groups in enumerate(folds):
        loc, rate, accel = states[split, groups].T
        motion = rate * t + 0.5 * accel * t**2
        physical = velocity_prior.signs(loc + motion)[:, 37:43]
        controls = [loc, loc + (-rate * t + 0.5 * accel * t**2)]
        contrasts.append(
            [
                np.mean((physical - velocity_prior.signs(c)[:, 37:43]) * measured[:, 37:43])
                for c in controls
            ]
        )
    gain, reverse = np.min(contrasts, axis=0)
    passed = bool(span <= 1000 and abs(v - local_velocity) <= 250 and gain > 0 and reverse > 0)
    return dict(
        m=float(x),
        velocity=float(v),
        quality=passed,
        fold_span_mps=span,
        midpoint_fold_span_m=float(np.ptp(states[..., 0])),
        local_difference_mps=float(abs(v - local_velocity)),
        gain_over_zero=float(gain),
        gain_over_reverse=float(reverse),
    )


def primary_summary(result):
    """Expose the FS01-reviewed state and evidence from the same strict clock and folds."""
    summary = dict(
        status=result["status"], eligible_frames=result.get("eligible_frames", 0), axes={}
    )
    if summary["status"] != "analyzed":
        if "reason" in result:
            summary["reason"] = result["reason"]
        return summary
    if not result["fleet_reference_available"]:
        return dict(summary, status="fleet_reference_unavailable")
    summary.update(
        midpoint_s=result.get("midpoint_s", 0.1),
        all_geometry_folds_feasible=result["geometry_screened"],
    )
    for axis, row in result["axes"].items():
        summary["axes"][axis] = axis_summary(
            row["curved_both"]["supported_indices"],
            row["curved_both"]["changing_indices"],
            row["curved_corroborated_mask_hex"],
            row["final_state"],
        )
    return summary


def axis_summary(supported, changing, masks, state):
    counts = [int(mask, 16).bit_count() for mask in masks]
    return dict(
        midpoint_m=state["m"],
        velocity_mps=state["velocity"],
        quality_passes=state["quality"],
        fold_span_mps=state["fold_span_mps"],
        midpoint_fold_span_m=state["midpoint_fold_span_m"],
        local_difference_mps=state["local_difference_mps"],
        gain_over_zero=state["gain_over_zero"],
        gain_over_reverse=state["gain_over_reverse"],
        supported_bits=len(supported),
        changing_bits=len(changing),
        supported_indices=supported,
        changing_indices=changing,
        supported_mask_hex=f"{sum(1 << b for b in supported):016x}",
        changing_mask_hex=f"{sum(1 << b for b in changing):016x}",
        bit_frames=sum(counts),
        maximum_frame_bits=max(counts, default=0),
        all64_supported_frames=counts.count(64),
    )


def evaluate_axis(time, obs, original, folds, lines, original_lines, curved, *, midpoint_s=0.1):
    centered = time - midpoint_s
    votes, winners = held_votes(
        time, obs, folds, lines, np.ones(len(time), dtype=bool), midpoint_s=midpoint_s
    )
    reference = np.empty_like(votes)
    for split, groups in enumerate(folds):
        old = original_lines[split, groups]
        reference[split] = velocity_prior.signs(old[..., 0] + old[..., 1] * centered[:, None])
    common = scored(votes, original, folds)
    refined = fine_motion.held_votes(time, obs, folds, winners, votes, midpoint_s=midpoint_s)
    finer_common = scored(refined, original, folds)
    fine_mask, fine_ones = corroborated_signs(
        refined, finer_common["supported_indices"], original, obs
    )
    curved_common = scored(curved, original, folds)
    curved_joint = scored(curved, obs, folds)
    both_indices = sorted(
        set(curved_common["supported_indices"]) & set(curved_joint["supported_indices"])
    )
    both_changing = sorted(
        set(curved_common["changing_indices"]) & set(curved_joint["changing_indices"])
    )
    curved_mask, curved_ones = corroborated_signs(curved, both_indices, original, obs)
    mask, _ = corroborated_signs(votes, common["supported_indices"], original, obs)
    return dict(
        baseline=scored(reference, original, folds),
        common=common,
        weighted=scored(votes, obs, folds),
        finer_common=finer_common,
        finer_joint=scored(refined, obs, folds),
        finer_corroborated_mask_hex=fine_mask,
        finer_one_bits_hex=fine_ones,
        curved_common=curved_common,
        curved_joint=curved_joint,
        curved_both=dict(
            supported_count=len(both_indices),
            supported_indices=both_indices,
            changing_count=len(both_changing),
            changing_indices=both_changing,
        ),
        curved_corroborated_mask_hex=curved_mask,
        curved_one_bits_hex=curved_ones,
        velocity_mps=float(np.median(winners[0, :, 0, 1])),
        vote_center_midpoint_m=lines[..., 0].tolist(),
        vote_center_velocity_mps=lines[..., 1].tolist(),
        fold_midpoint_m=winners[..., 0].tolist(),
        fold_velocity_mps=winners[..., 1].tolist(),
        primary_vote=votes[0, :, 0].tolist(),
        primary_target_soft=obs[:, 0].tolist(),
        primary_common_soft=original[:, 0].tolist(),
        corroborated_mask_hex=mask,
    )


def fit_geometry(times, joint, folds, envelope, *, midpoint_s=0.1):
    alternatives = []
    if envelope is not None and envelope.get("status") == "available":
        line_search = [
            training_lines(
                times, joint[:, i], folds, a, with_alternatives=True, midpoint_s=midpoint_s
            )
            for i, a in enumerate("XY")
        ]
        fitted = np.stack([lines for lines, _ in line_search])
        alternatives = [lookups for _, lookups in line_search]
    else:
        fitted = np.stack(
            [
                training_lines(times, joint[:, i], folds, a, midpoint_s=midpoint_s)
                for i, a in enumerate("XY")
            ]
        )
    choices = []
    if envelope is not None:
        from tools.rooftop_burst_replay import orbit_feasibility

        for split, groups in enumerate(folds):
            for fold in range(xy_motion.FOLDS):
                training = groups != fold
                for arm, name in enumerate(ARMS):
                    pair = fitted[:, split, fold, arm]
                    choice = orbit_feasibility.select_exponents(
                        pair[:, 0],
                        pair[:, 1],
                        times[training] - midpoint_s,
                        joint[training, :, arm],
                        envelope,
                    )
                    if (
                        alternatives
                        and choice.get("original_feasible") is False
                        and (choice["status"] != "scaled_from_exponent_evidence")
                    ):
                        other = np.asarray([lookup[split, fold, arm]() for lookup in alternatives])
                        choice = orbit_feasibility.rescue_velocity_basin(
                            choice,
                            other[:, 0],
                            other[:, 1],
                            times[training] - midpoint_s,
                            joint[training, :, arm],
                            envelope,
                        )
                    pair[:, 0], pair[:, 1] = choice["midpoint_m"], choice["velocity_mps"]
                    choices.append(dict(split=split, fold=fold, placement=name, **choice))
    return fitted, choices


def analyze(
    reader,
    track,
    data,
    baseline,
    *,
    observations=None,
    envelope=None,
    held_forecasts=None,
    local_velocities=None,
):
    """Produce an independent clock sidecar from the full, unchanged baseline ledger."""
    midpoint_s = baseline.get("time_origin_s", 0.1)
    result = dict(
        schema=SCHEMA,
        method=METHOD,
        burst=baseline["burst"],
        clock=baseline["clock"],
        reference_method=velocity_prior.ALGORITHM_NAME,
        status=baseline["status"],
        placements=list(ARMS),
        seeds=list(xy_motion.SEEDS),
        bit_indices_lsb0=list(range(64)),
        slot=[],
        time_s=[],
        folds=[],
        axes={},
        fleet_reference_available=envelope is not None and envelope.get("status") == "available",
        reference_eligible_frames=int(baseline.get("eligible_frames", 0)),
        eligible_frames=0,
    )
    if baseline["status"] != "analyzed":
        if observations is not None:
            finite = np.logical_and.reduce(
                [np.isfinite(observations["fields"][key]).all(axis=(1, 2)) for key in ("x", "y")]
            )
            slots = np.asarray(observations["slot"])[finite]
            result.update(
                eligible_frames=len(slots),
                slot=slots.tolist(),
                time_s=np.asarray(observations["time_s"])[finite].tolist(),
                control_displacements=np.asarray(observations["displacements"])[finite].tolist(),
            )
        result.update(reason=baseline["reason"])
        return result
    if observations is None:
        observations = read_observations(reader, track, data)
    measured_slots = np.asarray(observations["slot"], dtype=int)
    if not np.all(np.diff(measured_slots) > 0):
        raise ValueError("expected unique increasing frame slots in joint observations")
    joint = np.stack([observations["fields"][a] for a in ("x", "y")], axis=1)
    eligible = np.flatnonzero(data["eligible"])
    common = np.asarray(data["xy_evidence"])
    if joint.shape != (len(measured_slots), 2, 4, 64) or common.shape != (len(eligible), 2, 4, 64):
        raise ValueError("malformed four-placement coordinate observations")
    has_baseline = np.isin(measured_slots, baseline["slot"])
    keep = np.isfinite(joint).all(axis=(1, 2, 3)) & has_baseline
    slots, joint = measured_slots[keep], joint[keep]
    times = np.asarray(observations["time_s"])[keep]
    old_index = np.searchsorted(eligible, slots)
    if (
        np.any(old_index >= len(eligible))
        or not np.array_equal(eligible[old_index], slots)
        or not np.array_equal(times, np.asarray(data["times"])[slots])
    ):
        raise ValueError("joint measurements do not match the baseline's physical frame grid")
    original = common[old_index]
    if not np.isfinite(original).all():
        raise ValueError("baseline declared nonfinite four-placement observations eligible")
    result.update(slot=slots.tolist(), time_s=times.tolist(), eligible_frames=len(slots))
    result["control_displacements"] = np.asarray(observations["displacements"])[keep].tolist()
    if len(slots) < xy_motion.MIN_FRAMES:
        result.update(
            status="insufficient_frames", reason="Too few complete matched joint apertures"
        )
        return result
    folds = np.array(
        [
            xy_motion.frame_folds(baseline["burst"], baseline["clock"], slots, seed)
            for seed in xy_motion.SEEDS
        ]
    )
    same = np.array_equal(slots, baseline["slot"])
    if same and not np.array_equal(folds, baseline["folds"]):
        raise ValueError("published random assignments disagree with the matched frame grid")
    if not same:
        # The local velocity diagnostic must use precisely the matched apertures.
        matched = dict(
            data, eligible=np.isin(np.arange(len(data["eligible"])), slots), xy_evidence=original
        )
        legacy = xy_motion.analyze(
            baseline["burst"], baseline["clock"], matched, duration_s=2 * midpoint_s
        )
        baseline = velocity_prior.analyze(matched, legacy)
    result.update(status="analyzed", folds=folds.tolist(), reused_baseline_lines=same)
    if midpoint_s != 0.1:
        result["midpoint_s"] = midpoint_s
    fitted, result["geometry"] = fit_geometry(times, joint, folds, envelope, midpoint_s=midpoint_s)
    target_choices = [choice for choice in result["geometry"] if choice["placement"] == "target"]
    from tools.rooftop_burst_replay.orbit_feasibility import summarize_folds

    result["geometry_summary"] = summarize_folds(target_choices)
    result["geometry_screened"] = result["geometry_summary"]["all_folds_feasible"]
    result["geometry_ambiguous_folds"] = result["geometry_summary"]["ambiguous_folds"]
    curved, paths = curved_motion.held_votes(
        times,
        joint,
        folds,
        fitted,
        final_path_bits=CURVED_PATH_BITS,
        return_paths=True,
        midpoint_s=midpoint_s,
    )
    if held_forecasts is not None:
        # Retain only unanimous target predictions. Every vote excluded this physical frame.
        signed = np.sign(curved[:, :, :, 0]).astype(np.int8)
        unanimous = np.where((signed == signed[:, :1]).all(axis=1), signed[:, 0], 0)
        held_forecasts.update({int(s): unanimous[:, k] for k, s in enumerate(slots)})
    result["curved_forecast"] = dict(
        method="finest-training-path-v1",
        output="hard_sign",
        bit_indices_lsb0=list(CURVED_PATH_BITS),
    )
    for i, axis in enumerate("XY"):
        ledger = baseline["axes"][axis]
        if local_velocities is not None:
            local_velocities[axis] = ledger["quality"]["local_mps"]
        old_lines = np.stack((ledger["fold_midpoint_m"], ledger["fold_velocity_mps"]), axis=-1)
        result["axes"][axis] = evaluate_axis(
            times,
            joint[:, i],
            original[:, i],
            folds,
            fitted[i],
            old_lines,
            curved[i],
            midpoint_s=midpoint_s,
        )
        result["axes"][axis]["final_state"] = state_summary(
            paths[i], times - midpoint_s, folds, original[:, i, 0], ledger["quality"]["local_mps"]
        )
        result["axes"][axis]["geometry_screened_velocity_mps"] = (
            result["axes"][axis]["velocity_mps"] if result["geometry_screened"] else None
        )
    return result
