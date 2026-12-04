"""Paired random-held tests of constant velocity, acceleration and jerk on one second of IQ."""

import json

import numpy as np

from tools.rooftop_burst_replay import velocity_prior

MODELS = ("linear", "quadratic", "cubic")
MID_BITS = np.arange(20, 37, dtype=np.uint64)
JERKS = (-0.005, 0.005, -0.01, 0.01, -0.02, 0.02, -0.03, 0.03, -0.05, 0.05)


def predicted_signs(state, t):
    x, v, a, j = state
    position = x + (v * t + a * (0.5 * t * t) + (j / 6) * t * t * t)
    words = np.ascontiguousarray(position, dtype=np.float64).view(np.uint64)
    return 1 - 2 * ((words[:, None] >> MID_BITS) & 1).astype(np.int8)


def refine(degree, seed, times, soft, first_stage):
    state = seed.copy()
    readout = soft[:, 20:37]
    best = state.copy()
    merit = np.sum(predicted_signs(state, times) * readout)
    widths = np.spacing(abs(state[0])) * np.exp2(np.arange(52))
    step_grid = velocity_prior.native().step_trajectory
    for stage in range(first_stage, 18):
        step = 2.0**-stage
        bits = np.flatnonzero((widths >= 4 * step) & (widths <= 64 * step))
        if len(bits):
            step_grid(degree, times, soft, len(times), bits[0], bits[-1], step, state)
            score = np.sum(predicted_signs(state, times) * readout)
            if score > merit:
                best, merit = state.copy(), score
    return best, merit


def nested(seed, times, soft):
    """Start all models from this fold's RF state and choose coefficients on training signs."""
    line = refine(1, np.array([*seed[:2], 0.0, 0.0]), times, soft, 0)
    accelerated = refine(2, np.array([*seed, 0.0]), times, soft, 0)
    quadratic = max((accelerated, line), key=lambda fit: fit[1])
    cubic = quadratic
    for jerk in JERKS:
        trial = quadratic[0].copy()
        trial[3] = jerk
        candidate = refine(3, trial, times, soft, 9)
        if candidate[1] > cubic[1]:
            cubic = candidate
    return [candidate[0] for candidate in (line, quadratic, cubic)]


def evaluate_axis(times, folds, seeds, joint, common, quality):
    count = len(times)
    if (
        seeds.shape != (3, 4, 3)
        or joint.shape != (count, 64)
        or common.shape != joint.shape
        or not all(np.isfinite(x).all() for x in (seeds, joint, common))
    ):
        raise ValueError("malformed one-second RF coordinate ledger")
    states = {key: [] for key in MODELS}
    correct = np.zeros((3, 2), dtype=int)
    possible = np.zeros(2, dtype=int)
    readings = np.stack((joint[:, 20:37], common[:, 20:37]))
    for split, assignment in enumerate(folds):
        for fold, seed in enumerate(seeds[split]):
            held = assignment == fold
            fits = nested(seed, times[~held], np.ascontiguousarray(joint[~held]))
            held_signs = np.sign(readings[:, held])
            possible += np.count_nonzero(held_signs, axis=(1, 2))
            for index, fit in enumerate(fits):
                predicted = predicted_signs(fit, times[held])
                correct[index] += np.sum(predicted == held_signs, axis=(1, 2))
                states[MODELS[index]].append(fit.tolist())
    result = {}
    for index, model in enumerate(MODELS):
        velocities = np.asarray(states[model])[:, 1]
        result[model] = dict(
            joint129_agreement=float(correct[index, 0] / possible[0]) if possible[0] else None,
            sss17_agreement=float(correct[index, 1] / possible[1]) if possible[1] else None,
            joint129_correct=int(correct[index, 0]),
            joint129_scored=int(possible[0]),
            sss17_correct=int(correct[index, 1]),
            sss17_scored=int(possible[1]),
            velocity_mps=float(np.median(velocities)),
            fold_span_mps=float(np.ptp(velocities)),
            quality_passes=bool(quality),
            fold_states=states[model],
        )
    return result


def measure(output, primary, *, observations=None):
    measurements = {}
    for clock in primary["clocks"]:
        number = clock["clock"]
        motion = clock.get("motion", {}).get("axes", {})
        if not all(motion.get(a, {}).get("midpoint_m") is not None for a in "XY"):
            measurements[number] = dict(status="unavailable", reason="no fitted X/Y trajectory")
            continue
        fitted = json.loads((output / clock["motion_artifact"]).read_bytes())
        baseline = (
            observations[number]
            if observations and number in observations
            else json.loads((output / clock["reference_motion_artifact"]).read_bytes())
        )
        if fitted["slot"] != baseline["slot"] or fitted["folds"] != baseline["folds"]:
            raise ValueError("one-second coordinate fits disagree on random held frame slots")
        if fitted["time_s"] != baseline["time_s"] or len(set(fitted["slot"])) != len(
            fitted["slot"]
        ):
            raise ValueError("misaligned one-second coordinate times or repeated frame slot")
        times = np.asarray(fitted["time_s"]) - 0.5
        folds = np.asarray(fitted["folds"])
        if (
            folds.shape != (3, len(times))
            or not np.all((times >= -0.5) & (times < 0.5))
            or not all(np.array_equal(np.unique(labels), np.arange(4)) for labels in folds)
        ):
            raise ValueError("expected three random four-fold splits inside one science second")
        axes = {}
        for a in "XY":
            soft = baseline["axes"][a]
            axes[a] = evaluate_axis(
                times,
                folds,
                np.asarray(fitted["axes"][a]["fold_states"], dtype=float),
                np.asarray(soft["primary_target_soft"], dtype=float),
                np.asarray(soft["primary_common_soft"], dtype=float),
                motion[a]["quality_passes"] and times.min() <= 0 <= times.max(),
            )
        measurements[number] = dict(
            status="measured",
            axes=axes,
            epoch_s=0.5,
            held_bits_lsb0=[20, 36],
            frames=len(times),
            random_four_fold_repeats=3,
            midpoint_observed=bool(times.min() <= 0 <= times.max()),
            quality_basis="published FULLSAMP03 axis gate and observations spanning midpoint",
            state_units=["m", "m/s", "m/s²", "m/s³"],
        )
    return measurements
