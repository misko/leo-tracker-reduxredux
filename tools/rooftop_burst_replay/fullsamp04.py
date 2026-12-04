"""Promoted FS03 fixed-phase quadratic timing and add-only held-frame coordinate readings."""

import hashlib
import json
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import fullsamp04_confidence as confidence
from . import motion_candidate, quadratic_timing, sync, xy_motion

ALGORITHM = "FULLSAMP04"
CALIBRATION_SHA256 = "68499d58215f704092e0fd6699f81bc6e121282c24d212544eea84f58b94af65"


@lru_cache(maxsize=1)
def calibration():
    raw = Path(__file__).with_name("fullsamp04_calibration.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != CALIBRATION_SHA256:
        raise ValueError("unexpected FULLSAMP04 confidence calibration")
    return json.loads(raw)


def rules(burst):
    model = calibration()
    triplet = burst.split("-")[0]
    held = model["triplet_folds"].get(triplet)
    words = model["prospective"] if held is None else model["held_triplet_masks"][held]
    return ((np.asarray(words, dtype=np.uint64)[:, :, None] >> confidence.BITS) & 1).astype(bool)


def acquire(iq, source, track):
    arc = sync.source_aperture(source)
    templates = [
        ref / np.linalg.norm(ref)
        for ref in sync.wide.sync_templates(sync.wide.axis_model("X")[1], arc.center_bin, arc.width)
    ]
    grid, stats = quadratic_timing.gates(iq, track, templates, orders=(("quad", 2),))
    native = np.isfinite(grid["base_start"])
    quad = np.isfinite(grid["quad_start"])
    controls = {k: int(stats["quad_" + k]) for k in sync.ARM_SPECS if k != "target"}
    admitted = quad & ~np.logical_or.reduce([grid["quad_" + k] for k in controls])
    added = admitted & ~native
    slots = list(track["slots"])
    for i in np.flatnonzero(added):
        predicted = int(grid["quad_predicted_eighths"][i])
        others = {}
        for name, (offset, lag) in sync.ARM_SPECS.items():
            placement = sync.measure(iq, predicted, lag, templates, grid["cfo"][i], offset)
            if name == "target":
                if (
                    not placement
                    or not placement["accepted"]
                    or placement["sample_index"] != grid["quad_start"][i]
                ):
                    raise ValueError("quadratic batch and native preamble gates disagree")
                target = placement
            elif placement:
                others[name] = placement
        slots[i] = dict(slots[i], target=target, controls=others, predicted_sample=predicted / 8)
    result = dict(
        clock=0,
        baseline_starts=int(native.sum()),
        quadratic_starts=int(quad.sum()),
        accepted_starts=int((native | added).sum()),
        added_starts=int(added.sum()),
        controls=controls,
        tested=int(stats["quad_tested"]),
        rejected_control_coincidences=int((quad & ~admitted & ~native).sum()),
        slots=[],
    )
    for i, s in enumerate(slots):
        target = s["target"]
        sample = target["sample_index"] if target is not None else s["predicted_sample"]
        result["slots"].append(
            dict(
                slot=i,
                time_s=None if sample is None else sample / sync.RATE,
                baseline=bool(native[i]),
                quadratic=bool(quad[i]),
                accepted=bool(native[i] or added[i]),
            )
        )
    return dict(track, slots=slots), result, added


def z_folds(recording, number, original, new, slot_count):
    labels = quadratic_timing.stable_folds(recording, number, slot_count, None)
    raw = np.asarray(original, dtype=int)
    if not np.isin(raw, new).all():
        raise ValueError("a native Z aperture was lost")
    for i, seed in enumerate(xy_motion.SEEDS):
        labels[i, raw] = xy_motion.frame_folds(recording, number, raw, seed)
    return labels[:, new]


def fields(observations):
    count = len(observations["slot"])
    common = np.asarray([r[2] for r in observations["fullsamp03_rows"]]).reshape(count, 2, 4, 64)
    joint = np.stack([observations["fields"][a] for a in "xy"], axis=1)
    return joint.transpose(0, 2, 1, 3), common.transpose(0, 2, 1, 3)


def direct(observations, joint, common):
    """Conditional D24 signs with an equal-budget null on every colocated displacement."""
    native = np.concatenate((joint, observations["fields"]["z"][:, :, None]), axis=2)
    second = np.concatenate((common, observations["short_z"][:, :, None]), axis=2)
    available = np.isfinite(native).all(axis=1) & np.isfinite(second).all(axis=1)
    decisions = np.zeros_like(native, dtype=bool)
    for p in range(4):
        others = [a for a in range(4) if a != p]
        agree = (native[:, p] * second[:, p]) > 0
        decisions[:, p] = (
            available
            & agree
            & (abs(native[:, p]) >= 0.65)
            & (abs(second[:, p]) >= 0.65)
            & (abs(native[:, p]) > abs(native[:, others]).max(axis=1))
            & (abs(second[:, p]) > abs(second[:, others]).max(axis=1))
        )
    result = dict(
        layout_bytes=24,
        phase_readouts=["joint-129", "sss-17"],
        basis="conditional_same_sign_and_stronger_than_three_controls_on_both_readers",
        placements=list(motion_candidate.ARMS),
        eligible_slots=observations["slot"].tolist(),
        axes={},
    )
    for a, axis in enumerate("XYZ"):
        mask = decisions[:, 0, a]
        result["axes"][axis] = dict(
            in_band_and_clean_by_bit=available[:, a].sum(axis=0).tolist(),
            counts_by_placement_and_bit=decisions[:, :, a].sum(axis=0).tolist(),
            mask_hex=motion_candidate.masks_hex(mask),
            one_bits_hex=motion_candidate.masks_hex(mask & (native[:, 0, a] < 0)),
        )
    return result


def extend(
    summary, fit, reference, observations, new, recording, number, *, midpoint_s=0.5, pregate=None
):
    """Keep every native mask and add only RF-corroborated forecasts on new physical slots."""
    joint, common = fields(observations)
    diagnostics = direct(observations, joint, common)
    good = np.isfinite(joint).all(axis=(1, 2, 3)) & np.isfinite(common).all(axis=(1, 2, 3))
    slots = observations["slot"][good]
    times = observations["time_s"][good]
    fitted = fit["status"] == "analyzed"
    folds = quadratic_timing.stable_folds(recording, number, len(new), fit if fitted else None)[
        :, slots
    ]
    added = new[slots]
    old_slots = np.asarray(fit["slot"], dtype=int)
    shared = np.isin(slots, old_slots)
    j, c = joint[good].astype(np.float32), common[good].astype(np.float32)
    incoming = dict(
        soft_joint=j[:, 0], soft_common=c[:, 0], control_joint=j[:, 1:], control_common=c[:, 1:]
    )
    shape = (2, len(slots), 64)
    test = np.zeros(shape, bool)
    votes = np.zeros(shape, dtype=np.int8)
    if pregate is not None:
        pregate.update(expanded_slot=slots, expanded_folds=folds, new_slot=slots[added])
    if fitted and (not np.array_equal(slots[shared], old_slots) or np.any(added & shared)):
        raise ValueError("FULLSAMP04 failed to retain a native trajectory frame")
    quality_ok = (
        fitted
        and summary.get("all_geometry_folds_feasible", False)
        and all(summary["axes"][a]["quality_passes"] for a in "XY")
    )
    if quality_ok and added.any():
        base_times = np.asarray(fit["time_s"]) - midpoint_s
        base_folds = np.asarray(fit["folds"])
        if not np.array_equal(folds[:, shared], base_folds):
            raise ValueError("new timing changed a training fold on a shared frame")
        base_joint = np.stack([reference["axes"][a]["primary_target_soft"] for a in "XY"], axis=1)
        states = np.asarray([fit["axes"][a]["fold_states"] for a in "XY"])
        centered = times - midpoint_s
        quality = confidence.disjoint_quality(
            states, base_times, base_folds, base_joint, centered, folds, j[:, 0]
        )
        rule = rules(recording)
        if pregate is not None:
            pregate["expanded_calibration"] = dict(
                states=states,
                base_times=base_times,
                base_folds=base_folds,
                base_joint=base_joint,
                centered=centered,
                folds=folds,
                rule=rule,
                eligible=np.zeros(shape, bool),
            )
        for a, axis in enumerate("XY"):
            v = np.array(
                [confidence.signs(states[a, s, labels], centered) for s, labels in enumerate(folds)]
            )
            votes[a] = np.sign(v.sum(axis=0))
            unanimous = (v == v[:1]).all(axis=0)
            supported = np.isin(confidence.BITS, fit["axes"][axis]["physical_supported_indices"])
            classes = 3 * unanimous + quality[a, :, None] + 1
            gate = confidence.control_gate(a, fit, incoming, shared, folds, centered)
            eligible = added[:, None] & unanimous & supported & gate[:, 0]
            test[a] = eligible & rule[a][classes, np.arange(64)]
            if pregate is not None:
                pregate["expanded_calibration"]["eligible"][a] = eligible
    if pregate is not None:
        pregate["expanded_signs"] = np.where(test, votes, 0)
        pregate["expanded_vote"] = votes
    primary = dict(summary, axes={**summary["axes"]}, eligible_frames=len(slots))
    ledger = dict(
        schema="leo.rooftop-fullsamp04-motion/v1",
        algorithm_name=ALGORITHM,
        recording=recording,
        clock=number,
        status=primary["status"],
        slot=slots.tolist(),
        folds=folds.tolist(),
        time_s=times.tolist(),
        seeds=list(xy_motion.SEEDS),
        eligible_frames=len(slots),
        axes={},
    )
    evidence = {}
    for a, axis in enumerate("XY"):
        passed_j = test[a] & (np.sign(j[:, 0, a]) == votes[a])
        passed_c = test[a] & (np.sign(c[:, 0, a]) == votes[a])
        extra = passed_j & passed_c
        word = extra.copy()
        ones = extra & (votes[a] < 0)
        before = np.zeros(64, int)
        if fitted:
            native = fit["axes"][axis]
            base_mask = confidence.unpack(native["corroborated_mask_hex"])
            word[shared] = base_mask
            ones[shared] = confidence.unpack(native["one_bits_hex"])
            before = base_mask.sum(axis=0)
            mask_hex = motion_candidate.masks_hex(word)
            primary["axes"][axis] = dict(
                summary["axes"][axis],
                bit_frames=int(word.sum()),
                maximum_frame_bits=int(word.sum(axis=1).max(initial=0)),
                all64_supported_frames=int(np.all(word, axis=1).sum()),
            )
            ledger["axes"][axis] = dict(
                summary=primary["axes"][axis],
                fold_states=native["fold_states"],
                corroborated_mask_hex=mask_hex,
                one_bits_hex=motion_candidate.masks_hex(ones),
            )
        evidence[axis] = dict(
            baseline_readings=int(before.sum()),
            added_readings=int(extra.sum()),
            total_readings=int(word.sum()),
            forecast_tests=int(test[a].sum()),
            joint_matches=int(passed_j.sum()),
            common_matches=int(passed_c.sum()),
            tested_by_bit=test[a].sum(axis=0).tolist(),
            added_by_bit=extra.sum(axis=0).tolist(),
            baseline_by_bit=before.tolist(),
        )
    return primary, ledger, evidence, diagnostics
