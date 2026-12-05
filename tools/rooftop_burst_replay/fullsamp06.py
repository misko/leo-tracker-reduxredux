"""FULLSAMP06 research readout of the nominal D24 XYZ carriers on a one-second clock."""

import numpy as np

from . import fullsamp05_windows as windows
from . import fullsamp06_joint as joint

ALGORITHM = "FULLSAMP06"
METHOD = "joint-xyz-d24-crossfit-v1"
STEPS_M = (0.0625, 0.015625, 0.00390625, 0.0009765625, 0.000244140625)
EXTRA_STEPS_M = tuple(STEPS_M[-1] / 4**i for i in range(1, 12))
ORIGINAL_PROFILE = "velocity_raw_deep"
RECOMMENDED = "original_first_symmetric_xyz"
# (second velocity seed, eleven extra grid steps, calibrated low-carrier weights)
PROFILES = {
    "refined": (False, False, False),
    "carrier_deep": (False, True, True),
    "velocity": (True, False, False),
    "both": (True, True, True),
    "raw_deep": (False, True, False),
    ORIGINAL_PROFILE: (True, True, False),
    RECOMMENDED: (True, True, False),
}
PLACEMENTS = ("target", "following_symbol", "displaced_342us", "displaced_620us")
ARM_NAMES = ("without_z", "with_z")
SEED_RECIPE = "6a2b2f7c71b8c30f7e8308690b413d89e6a06af8e38bf0479faabc46c6efeb92"
BITS = np.arange(64, dtype=np.uint64)
OFFSETS = np.array(np.meshgrid(np.arange(-4, 5), np.arange(-4, 5))).reshape(2, -1).T
# On equal scores retain the existing state. Other ties follow the frozen grid's order.
OFFSETS = np.vstack(([0, 0], OFFSETS[(OFFSETS != 0).any(axis=1)]))


def refine_axis(position, velocity, acceleration, time, signs, steps=STEPS_M):
    """Fit local residuals on the training rows in midpoint-relative seconds."""
    search = joint.Axis(time, signs)
    for step in steps:
        positions = position + OFFSETS[:, 0] * step
        velocities = velocity + OFFSETS[:, 1] * step * 2
        best = np.argmax(search.score(positions, velocities, acceleration, step, 10_000))
        position, velocity = positions[best], velocities[best]
    return position, velocity


def _validate_rows(recording, slot, counter8, time, fold, soft):
    size = len(time)
    if time.shape != (size,) or any(v.shape != (size,) for v in (slot, counter8, fold)):
        raise ValueError("Inconsistent physical frame roster")
    if any(v.dtype.kind not in "iu" for v in (slot, counter8, fold)):
        raise ValueError("Frame slots, counters and fold labels must be integers")
    if soft.shape != (size, 2, 4, 3, 64):
        raise ValueError("Expected both phase readers, four placements and 64 bits per axis")
    if np.any(~np.isfinite(time)) or np.any((time < 0) | (time >= 1)):
        raise ValueError("Frame falls outside the one-second science interval")
    ticks = np.rint(time * 480_000_000).astype(np.int64)
    if size and (
        np.any(np.diff(slot) <= 0)
        or np.any(np.diff(ticks) <= 0)
        or np.any(counter8 - ticks != counter8[0] - ticks[0])
        or (counter8[0] - ticks[0]) % 8
        or not np.array_equal(time, ticks / 480_000_000)
    ):
        raise ValueError("Frame counters and times do not share one science counter origin")
    if not np.array_equal(fold, windows.receiver_folds(recording, ticks)):
        raise ValueError("Frame labels differ from the FULLSAMP05 physical receiver folds")


def _frozen_seed(cache, held):
    if cache["statuses"][held] != "paired":
        return None
    state = np.stack(
        [cache[key][1, held] for key in ("mid_position", "mid_velocity", "mid_acceleration")]
    )
    if state.shape != (3, 3) or not np.isfinite(state).all():
        raise ValueError("Invalid archived joint state")
    return state


def _fresh_seed(seconds, measured):
    models = joint.fit_pair(seconds, measured)
    # Preserve the paired estimator's abstentions across the historical comparison.
    if any(models[name]["status"] != "fit" for name in ARM_NAMES):
        return None
    return np.array(
        [models["with_z"][key] for key in ("position_m", "velocity_mps", "acceleration_mps2")]
    )


def _refine_state(state, time, training, steps):
    p, v, a = state
    pp, vv = np.array(
        [refine_axis(p[j], v[j], a[j], time, training[:, j], steps) for j in range(3)]
    ).T
    return np.stack([pp, vv, a])


def _forecast(state, time):
    p, v, a = state
    return p + time * v + 0.5 * time * time * a


def _direct_counts(observed, model):
    from . import fullsamp06_carrier as carrier

    result = {
        k: [] for k in ("previous_calls", "calibrated_calls", "gained", "lost", "opposite", "same")
    }
    for placement in range(4):
        old = carrier.baseline_calls(observed, placement)
        new = carrier.direct_calls(observed, model, placement)
        masks = (
            old != 0,
            new != 0,
            (old == 0) & (new != 0),
            (old != 0) & (new == 0),
            old * new < 0,
            old * new > 0,
        )
        for counts, mask in zip(result.values(), masks, strict=True):
            counts.append(mask.sum(axis=0).tolist())
    return result


def analyze_clock(
    recording,
    clock,
    slot,
    counter8,
    time,
    fold,
    soft,
    *,
    seeds=None,
    profile=RECOMMENDED,
    bounded_secondary=None,
):
    """Emit random-held XYZ predictions and matched RF agreement counts for each placement."""
    slot, counter8, time, fold = map(np.asarray, (slot, counter8, time, fold))
    soft = np.asarray(soft, dtype=np.float32)
    _validate_rows(recording, slot, counter8, time, fold, soft)
    if profile not in PROFILES:
        raise ValueError(f"Unknown FULLSAMP06 candidate profile: {profile}")
    second, deep, calibrated = PROFILES[profile]
    if calibrated:
        from . import fullsamp06_carrier as carrier

        model = carrier.load_model()
    clean = np.isfinite(soft).all(axis=(1, 2, 3, 4))
    fold_counts = np.bincount(fold[clean].astype(int), minlength=4)
    if seeds is not None:
        if str(seeds["recipe"]) != SEED_RECIPE or list(seeds["arms"]) != list(ARM_NAMES):
            raise ValueError("Unknown frozen joint seed recipe")
        for key, actual in (
            ("slot", slot),
            ("counter8", counter8),
            ("fold", fold),
            ("time_s", time),
            ("clean", clean),
            ("fold_counts", fold_counts),
        ):
            if not np.array_equal(seeds[key], actual):
                raise ValueError(f"Frozen joint seed and clock disagree on {key}")
    states = []
    coarse = np.full((len(time), 3), np.nan)
    refined = np.full_like(coarse, np.nan)
    candidate = np.full_like(coarse, np.nan)
    for held in range(4):
        train = clean & (fold != held)
        test = clean & (fold == held)
        row = dict(held_fold=held, train_frames=int(train.sum()), held_frames=int(test.sum()))
        states.append(row)
        if clean.sum() < 24 or min(fold_counts) < 2:
            row["status"] = "insufficient_clean_frames"
            continue
        mean = soft[train, :, 0].mean(axis=1, dtype=np.float32)
        state = _fresh_seed(time[train], mean) if seeds is None else _frozen_seed(seeds, held)
        if state is None:
            row["status"] = "no_paired_seed"
            continue
        centered_train = time[train] - 0.5
        centered_test = (time[test] - 0.5)[:, None]
        trained = np.clip(mean, -1, 1)
        fine = _refine_state(state, centered_train, trained, STEPS_M)
        fitted = fine
        if second:
            from . import fullsamp06_seed

            millis = np.rint(time[train] * 480_000_000).astype(np.int64) // 480_000
            pv, chosen, reason, deltas = fullsamp06_seed.select_fold(
                centered_train, soft[train], millis, recording, np.r_[state[0], state[1]]
            )
            row["seed_selection"] = dict(
                selected=bool(chosen),
                reason=reason,
                score_deltas=[float(d) if np.isfinite(d) else None for d in deltas],
            )
            if chosen:
                alternate = np.stack([pv[:3], pv[3:], joint.acceleration(pv[:3], pv[3:])])
                fitted = _refine_state(alternate, centered_train, trained, STEPS_M)
        if deep:
            deep_training = carrier.training_soft(soft[train], model) if calibrated else trained
            fitted = _refine_state(fitted, centered_train, deep_training, EXTRA_STEPS_M)
        coarse[test] = _forecast(state, centered_test)
        refined[test] = _forecast(fine, centered_test)
        candidate[test] = _forecast(fitted, centered_test)
        row.update(
            status="paired",
            joint_position_m=state[0].tolist(),
            joint_velocity_mps=state[1].tolist(),
            refined_position_m=fine[0].tolist(),
            refined_velocity_mps=fine[1].tolist(),
            acceleration_mps2=state[2].tolist(),
            candidate_position_m=fitted[0].tolist(),
            candidate_velocity_mps=fitted[1].tolist(),
            candidate_acceleration_mps2=fitted[2].tolist(),
        )

    held = np.isfinite(refined).all(axis=1)
    observed = soft[held]
    sign = observed[:, 0] < 0
    qualified = (sign == (observed[:, 1] < 0)) & (np.abs(observed).min(axis=1) >= 0.55)

    def agreement(values):
        binary = np.ascontiguousarray(values[held], dtype="<f8").view("<u8")
        ones = ((binary[..., None] >> BITS) & 1).astype(bool)
        return ones[:, None] == sign

    before, after, trial = agreement(coarse), agreement(refined), agreement(candidate)
    counts = {
        name: mask.sum(axis=0).tolist()
        for name, mask in (
            ("eligible", qualified),
            ("coarse_correct", qualified & before),
            ("refined_correct", qualified & after),
            ("gain", qualified & ~before & after),
            ("loss", qualified & before & ~after),
            ("candidate_correct", qualified & trial),
            ("candidate_gain_vs_refined", qualified & trial & ~after),
            ("candidate_loss_vs_refined", qualified & ~trial & after),
        )
    }
    result = dict(
        schema="leo.rooftop-fullsamp06-shadow-clock/v1",
        algorithm_name=ALGORITHM,
        method=METHOD,
        profile=profile,
        recording=recording,
        clock=int(clock),
        layout_bytes=24,
        frame_fold_seed=windows.FOLD_SEED,
        midpoint_s=0.5,
        native_frames=len(time),
        paired_held_frames=int(held.sum()),
        slot=slot.tolist(),
        counter8=counter8.tolist(),
        fold=fold.tolist(),
        time_s=time.tolist(),
        states=states,
        held_rows=np.flatnonzero(held).tolist(),
        coarse_xyz_m=coarse[held].tolist(),
        refined_xyz_m=refined[held].tolist(),
        candidate_xyz_m=candidate[held].tolist(),
        bit_order="LSB 0 to MSB 63",
        placements=list(PLACEMENTS),
        axes=list("XYZ"),
        held_frame_bit_counts=counts,
        **(
            {
                "conditional_low_direct_counts": _direct_counts(observed, model),
                "carrier_calibration_sha256": carrier.MODEL_SHA256,
            }
            if calibrated
            else {}
        ),
    )
    if profile == RECOMMENDED:
        from . import fullsamp06_trajectory

        result.update(
            schema="leo.rooftop-fullsamp06-clock/v2",
            method="original-first-symmetric-xyz-d24-v1",
            original_profile=ORIGINAL_PROFILE,
            trajectory=fullsamp06_trajectory.select(
                result, time, fold, soft, bounded_secondary, OFFSETS, STEPS_M + EXTRA_STEPS_M
            ),
        )
    return result
