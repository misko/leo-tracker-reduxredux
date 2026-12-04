"""Frozen FS03 confidence features, random held-frame votes and three placement controls."""

import numpy as np

AXES = ("X", "Y")
BITS = np.arange(64, dtype=np.uint64)


def signs(states, time):
    """Binary64 position words, matched to the frozen research operation order."""
    x, v, a = states.T
    words = np.ascontiguousarray(x + (v * time + a * (0.5 * time * time))).view(np.uint64)
    return 1 - 2 * ((words[:, None] >> BITS) & 1).astype(np.int8)


def pilot_agreement(state, t, pilot):
    pred = signs(np.broadcast_to(state, (len(t), 3)), t)[:, 44:]
    pilot = np.sign(pilot)
    finite = pilot != 0
    denominator = finite.sum(axis=1)
    return np.divide(
        ((pred == pilot) & finite).sum(axis=1),
        denominator,
        out=np.full(len(t), np.nan),
        where=denominator >= 10,
    )


def disjoint_quality(states, base_times, base_folds, base_joint, times, folds, joint):
    """Disjoint-frequency quality. Quartiles train on the baseline training complement."""
    codes = np.zeros((2, 3, len(times)), np.int8)
    for axis in range(2):
        opposite = 1 - axis
        for split in range(3):
            for fold, state in enumerate(states[opposite, split]):
                train = base_folds[split] != fold
                held = folds[split] == fold
                if not train.any():
                    raise ValueError("empty training complement")
                if not held.any():
                    continue

                baseline = pilot_agreement(
                    state, base_times[train], base_joint[train, opposite, 44:]
                )
                measured = pilot_agreement(state, times[held], joint[held, opposite, 44:])
                if np.isfinite(baseline).any():
                    low, high = np.nanquantile(baseline, [0.25, 0.75])
                    # Tied calibration cutoffs abstain from assigning both endpoints.
                    codes[axis, split, held] = np.where(
                        (measured >= high) & (measured > low),
                        1,
                        np.where((measured <= low) & (measured < high), -1, 0),
                    )
    return np.median(codes, axis=1).astype(np.int8)


def unpack(values):
    words = np.array([int(v, 16) for v in values], dtype=np.uint64)
    return ((words[:, None] >> BITS) & 1).astype(bool)


def control_gate(axis, fitted, incoming, shared, folds, middle):
    """Only shared training frames may admit a new/retained slot.

    Test the target-trained path at the target and three wrong placements on
    each training subfold. A held row never votes to admit its own readout.
    """
    ledger = np.asarray(fitted["axes"][AXES[axis]]["fold_states"])
    decision = np.ones((len(middle), 4, 64), bool)
    for split, assignment in enumerate(folds):
        for fold, state in enumerate(ledger[split]):
            held = assignment == fold
            if not held.any():
                continue
            train = shared & ~held
            allowed = np.ones((4, 64), bool)
            if len(np.unique(assignment[train])) != 3:
                decision[held] = False
                continue
            # No score recovery outside this fold's observed data interval.
            decision[held] &= (
                (middle[held] >= middle[train].min()) & (middle[held] <= middle[train].max())
            )[:, None, None]
            for group in range(4):
                if group == fold:
                    continue
                idx = np.flatnonzero(train & (assignment == group))
                if len(idx) < 6:
                    allowed[:] = False
                    break
                preds = signs(np.broadcast_to(state, (len(idx), 3)), middle[idx])
                for key in ("joint", "common"):
                    target = incoming["soft_" + key][idx, axis]
                    null = incoming["control_" + key][idx, :, axis]
                    # Require positive signed signal and a positive margin over
                    # every wrong placement within each random training group.
                    merit = (preds * target).mean(axis=0)
                    rivals = (preds[:, None] * null).mean(axis=0)
                    merits = np.vstack((merit, rivals))
                    # Each placement undergoes the same winner and null test.
                    runner = np.partition(merits, -2, axis=0)[-2]
                    allowed &= (merits > 0) & (merits > runner)
            decision[held] &= allowed
    return decision
