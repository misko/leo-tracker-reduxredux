"""FS02's marker-weighted acceleration fit on the original two RF phase readouts."""

import hashlib

import numpy as np

from tools.rooftop_burst_replay import curved_motion, fine_motion, motion_candidate, velocity_prior
from tools.rooftop_burst_replay.field_soft import BASE, LAYOUT, fields

# Fixed before the FS02 comparison, using the independent FS01 channel templates.
MARKER_FLIPS = {
    1: (8, 10, 44, 45, 51, 53),
    2: (8, 10, 45, 52),
    3: (8, 10, 45, 51, 52),
    4: (8, 10, 44),
}
GROUP_SEED = "marker-training-batches-v1"
POOL_SIZE = 25


def inputs(result, data, observations):
    """Match the raw native readouts to the exact published FULLSAMP02 fit slots."""
    if result["status"] != "analyzed":
        raise ValueError("FULLSAMP03 requires a fitted FULLSAMP02 clock")
    slots = np.asarray(result["slot"], dtype=int)
    observed_slots = np.asarray(observations["slot"])
    index = np.searchsorted(observed_slots, slots)
    if (
        np.any(np.diff(slots) <= 0)
        or np.any(np.diff(observed_slots) <= 0)
        or np.any(index >= len(observed_slots))
        or not np.array_equal(observed_slots[index], slots)
    ):
        raise ValueError("FULLSAMP03 observations disagree with the frame clock")
    if not np.asarray(data["eligible"])[slots].all():
        raise ValueError("FULLSAMP03 cannot use ineligible frames")
    rows = observations["fullsamp03_rows"]
    if len(rows) != len(observed_slots):
        raise ValueError("missing native phase or marker observations")
    marker, masks, common, following_common, following_joint = (
        np.stack(items) for items in zip(*(rows[i] for i in index), strict=True)
    )
    joint = np.stack([observations["fields"][a][index] for a in "xy"], axis=1)
    return dict(
        slot=slots,
        folds=np.asarray(result["folds"]),
        time_s=np.asarray(result["time_s"]),
        midpoint=result.get("midpoint_s", 0.1),
        centers=motion_candidate.vote_centers(result),
        common=common,
        joint=joint,
        following_common=following_common,
        following_joint=following_joint,
        marker_products=marker,
        marker_masks=masks,
    )


def marker_pass(unit, available, flips):
    """The frozen 25-frame channel gate is evaluated only on training target tones."""
    grid = unit.mean(axis=0)
    grid[BASE + 8 * LAYOUT + np.array(flips, dtype=int)] *= -1
    gate = fields.marker_report(grid, np.all(available, axis=0), LAYOUT)[0]
    return (
        gate["status"] != "out_of_band"
        and gate["training_coherence"] >= 0.75
        and gate["held_errors"] == 0
        and gate["held_projection"] >= 0.65
        and gate["independent_bpsk_carriers"] >= 12
        and gate["independent_bpsk_concentration"] >= 0.55
    )


def training_weights(unit, masks, slots, train, channel, key, split, fold):
    """Use 2:1 weights in mixed pools, neutral mean weight on leftover training frames."""
    seed = f"{GROUP_SEED}/{key}/{split}/{fold}"
    digest = hashlib.sha256(seed.encode()).digest()
    order = np.random.default_rng(int.from_bytes(digest[:8], "little")).permutation(len(train))
    batches = order[: len(order) // POOL_SIZE * POOL_SIZE].reshape(-1, POOL_SIZE)
    flips = MARKER_FLIPS.get(channel)
    flags = [
        bool(marker_pass(unit[train[b]], masks[train[b]], flips)) if flips is not None else False
        for b in batches
    ]
    active = any(flags) and not all(flags)
    ledger = dict(
        split=split,
        fold=fold,
        seed=seed,
        train=len(train),
        groups=len(batches),
        passed=sum(flags),
        active=active,
        template_available=flips is not None,
        pool_slots=slots[train[batches]].tolist(),
        pool_pass=flags,
    )
    if not active:
        return None, ledger
    weights = np.full(len(train), 1.0 + np.mean(flags))
    weights[batches] = 1.0 + np.asarray(flags)[:, None]
    return weights / weights.mean(), ledger


def low_forecast(line, acceleration, train, held, soft, baseline, count, half_span):
    """Release each low forecast at its FS02 precision stage; train on the local sign lattice."""
    state = np.asarray([*line, acceleration], dtype=np.float64)
    unit = np.spacing(abs(state[0]))
    widths = unit * np.exp2(np.arange(52))
    forecast = np.sign(baseline).astype(np.int8)
    if unit < np.finfo(float).tiny:
        # An exactly zero/subnormal coordinate has no usable normal binary64 step here.
        forecast[:, :count] = 0
        return forecast, state
    released = np.zeros(count, dtype=bool)
    grid = velocity_prior.native().fit_acceleration_grid
    for k in range(7, int(np.ceil(-np.log2(unit))) + 5):
        step = 2.0**-k
        sites = np.flatnonzero((widths >= 4 * step) & (widths <= 64 * step))
        if not len(sites):
            continue
        grid(
            train,
            soft,
            len(train),
            int(sites[0]),
            int(sites[-1]),
            half_span,
            step,
            acceleration,
            state,
        )
        bits = np.flatnonzero(~released & (widths[:count] >= 16 * step))
        if len(bits):
            positions = state[0] + (state[1] * held + 0.5 * state[2] * held**2)
            forecast[:, bits] = velocity_prior.signs(positions)[:, bits]
            released[bits] = True
    if not released.all():
        raise ValueError("binary64 low-bit forecast missed a precision stage")
    return forecast, state


def staged_forecast(position, velocity, acceleration, axis, train_time, soft, held_time, midpoint):
    """Release the native random-held bit predictions at each coarse-to-fine precision."""
    coarse, winner = fine_motion.neighborhood_vote(
        position,
        velocity,
        train_time,
        soft,
        held_time,
        acceleration=acceleration,
    )
    forecast, line = fine_motion.refine(
        winner,
        train_time,
        soft,
        held_time,
        coarse,
        acceleration=acceleration,
        return_path=True,
        final_path_bits=motion_candidate.CURVED_PATH_BITS,
    )
    return low_forecast(
        line, acceleration, train_time, held_time, soft, forecast, 24 - axis, midpoint
    )


def fit(data, recording_name, clock, channel, *, return_held_votes=False, pregate=None):
    """Fit each randomized training complement and return independently RF-corroborated signs."""
    slots = data["slot"]
    folds = data["folds"]
    common, joint, centers = (data[k] for k in ("common", "joint", "centers"))
    midpoint = data["midpoint"]
    times = data["time_s"] - midpoint
    markers, masks = data["marker_products"], data["marker_masks"]
    n = len(slots)
    if (
        midpoint not in (0.1, 0.2, 0.5)
        or np.any((times < -midpoint) | (times >= midpoint))
        or folds.shape != (3, n)
        or centers.shape != (2, 3, 4, 4, 2)
        or common.shape != joint.shape
        or joint.shape != (n, 2, 4, 64)
        or markers.shape != masks.shape
        or markers.shape != (n, len(fields.DATA))
        or any(not np.array_equal(np.unique(g), np.arange(4)) for g in folds)
        or not all(np.isfinite(x).all() for x in (times, centers, common, joint, markers))
    ):
        raise ValueError("invalid full-window frame grid, coarse centers or signed RF observations")
    marker_unit = markers / np.maximum(np.abs(markers), 1e-20)
    votes = np.empty((2, 3, n, 4, 64), dtype=np.int8)
    states = np.empty((2, 3, 4, 3))
    marker_folds = []
    for split, labels in enumerate(folds):
        for fold in range(4):
            held = labels == fold
            train = np.flatnonzero(~held)
            train_time, held_time = times[train], times[held]
            weights, ledger = training_weights(
                marker_unit,
                masks,
                slots,
                train,
                int(channel),
                f"{recording_name}.{clock}",
                split,
                fold,
            )
            marker_folds.append(ledger)
            for arm in range(4):
                position, velocity = centers[:, split, fold, arm].T
                acceleration = curved_motion.acceleration_xy(position, velocity)
                for ai in range(2):
                    soft = np.ascontiguousarray(joint[train, ai, arm], dtype=float)
                    if weights is not None:
                        soft *= weights[:, None]
                    votes[ai, split, held, arm], state = staged_forecast(
                        position[ai],
                        velocity[ai],
                        acceleration[ai],
                        ai,
                        train_time,
                        soft,
                        held_time,
                        midpoint,
                    )
                    if arm == 0:
                        states[ai, split, fold] = state
    axes = {}
    for ai, a in enumerate("XY"):
        short = motion_candidate.scored(votes[ai], common[:, ai], folds)
        wide = motion_candidate.scored(votes[ai], joint[:, ai], folds)
        shared = {
            k: sorted(set(short[k]) & set(wide[k]))
            for k in ("supported_indices", "changing_indices")
        }
        pred = votes[ai, :, :, 0]
        permit = (pred == pred[0]).all(axis=0) & np.isin(np.arange(64), shared["supported_indices"])
        if pregate is not None:
            pregate.setdefault("trajectory", {})[a] = np.where(permit, pred[0], 0)
        valid = permit & (pred[0] * common[:, ai, 0] > 0) & (pred[0] * joint[:, ai, 0] > 0)
        axes[a] = dict(
            **shared,
            decisions=np.where(valid, pred[0], 0),
            states=states[ai],
            held_agreement_by_bit=wide["held_agreement_by_bit"],
        )
    result = dict(axes=axes, marker_folds=marker_folds)
    if return_held_votes:
        result["held_votes"] = votes
    return result
