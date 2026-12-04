"""Publish the FS02-tested native-phase motion fit and its periodic low-bit fallback."""

import numpy as np

from tools.rooftop_burst_replay import fullsamp03_motion, motion_candidate, periodic_fallback

ALGORITHM = "FULLSAMP03"
SCHEMA = "leo.rooftop-fullsamp03-motion/v1"


def axis_result(physical, additions, inputs, axis_index, local_velocity):
    """Keep every physical decision. Only an unsupported index can receive fallback bits."""
    decisions = physical["decisions"].copy()
    known = set(physical["supported_indices"])
    if known.intersection(additions):
        raise ValueError("Periodic fallback overlaps supported physical bits")
    periodic = {}
    for bit, prediction in sorted(additions.items()):
        decisions[:, bit] = prediction.signs
        periodic[str(bit)] = dict(methods=list(prediction.methods), evidence=prediction.evidence)
    supported = sorted(known.union(additions))
    changing = sorted(set(physical["changing_indices"]).union(additions))
    states = physical["states"]
    state = motion_candidate.state_summary(
        states,
        inputs["time_s"] - inputs["midpoint"],
        inputs["folds"],
        inputs["common"][:, axis_index, 0],
        local_velocity,
    )
    mask = motion_candidate.masks_hex(decisions != 0)
    summary = motion_candidate.axis_summary(supported, changing, mask, state)
    summary.update(
        acceleration_mps2=float(np.median(states[0, :, 2])),
        physical_supported_bits=len(known),
        periodic_added_bits=len(additions),
    )
    ledger = dict(
        summary=summary,
        physical_supported_indices=sorted(known),
        physical_changing_indices=sorted(physical["changing_indices"]),
        physical_joint_held_agreement_by_bit=physical["held_agreement_by_bit"],
        periodic=periodic,
        fold_states=states.tolist(),
        corroborated_mask_hex=mask,
        one_bits_hex=motion_candidate.masks_hex(decisions < 0),
    )
    return summary, ledger


def analyze(
    baseline, reference_summary, data, observations, local_velocities, channel, *, pregate=None
):
    """Apply the promoted initial RF gates on exactly the baseline's random frame partitions."""
    summary = {**reference_summary, "axes": {}}
    ledger = dict(
        schema=SCHEMA,
        algorithm_name=ALGORITHM,
        reference_algorithm="FULLSAMP02",
        recording=baseline["burst"],
        clock=baseline["clock"],
        channel=channel,
        status=summary["status"],
        slot=baseline["slot"],
        time_s=baseline["time_s"],
        folds=baseline["folds"],
        seeds=baseline["seeds"],
        eligible_frames=summary["eligible_frames"],
        phase_readouts=["sss-17", "joint-129"],
        phase_correction="native",
        periodic_gate=periodic_fallback.METHOD,
        periodic_screen_seed=periodic_fallback.SCREEN_SEED,
        fold_state_units=["midpoint_m", "velocity_mps", "acceleration_mps2"],
        axes={},
    )
    if summary["status"] != "analyzed":
        ledger["reason"] = summary.get("reason", summary["status"])
        return summary, ledger

    inputs = fullsamp03_motion.inputs(baseline, data, observations)
    train, held = periodic_fallback.screen_split(len(inputs["slot"]))
    ledger["periodic_screen"] = dict(
        train_slots=inputs["slot"][train].tolist(), held_slots=inputs["slot"][held].tolist()
    )
    audit = {}
    if pregate is not None:
        pregate.update(native_slot=inputs["slot"], native_folds=inputs["folds"], periodic={})
        audit["pregate"] = pregate
    physical = fullsamp03_motion.fit(inputs, baseline["burst"], baseline["clock"], channel, **audit)
    additions = periodic_fallback.recover(
        inputs["slot"],
        inputs["folds"],
        inputs["common"],
        inputs["joint"],
        inputs["following_common"],
        inputs["following_joint"],
        {a: row["supported_indices"] for a, row in physical["axes"].items()},
        **({"pregate": pregate["periodic"]} if pregate is not None else {}),
    )
    ledger["marker_folds"] = physical["marker_folds"]
    for i, a in enumerate("XY"):
        summary["axes"][a], ledger["axes"][a] = axis_result(
            physical["axes"][a], additions[a], inputs, i, local_velocities[a]
        )
    return summary, ledger
