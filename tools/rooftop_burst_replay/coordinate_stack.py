"""Check XYZ signs on randomly held-out frames with a time-clustered sign-flip null."""

import numpy as np

from .linear_carrier import FOLD_COUNT, FOLD_SEED

METHOD = "random-frame-xyz-stack-v1"


def assess(values, groups, clusters, family):
    from .payload import xyz

    if (
        values.shape != (len(groups), 5, 192)
        or groups.shape != clusters.shape
        or not np.isin(groups, [0, 1]).all()
        or not np.isin(clusters, np.arange(xyz.soft.NUM_BLOCKS)).all()
        or family < 1
    ):
        raise ValueError("Expected aligned coordinate frames, two groups and valid noise clusters")
    if any(len(np.unique(clusters[groups == g])) < 2 for g in (0, 1)):
        return []
    sites = np.flatnonzero(np.isfinite(values[:, :4]).all(axis=(0, 1)))
    if not len(sites):
        return []
    occupied = np.unique(clusters)
    observed = np.stack([values[groups == g].mean(axis=0) for g in (0, 1)])
    margins = xyz.soft.margins(observed[:, :4, sites])
    # Flip a physical cluster together in both random groups. Adjacent frames can
    # share channel and noise conditions even when assigned to different groups.
    flips = 1 - 2.0 * ((np.arange(2 ** len(occupied))[:, None] >> np.arange(len(occupied))) & 1)
    simulated = []
    for g in (0, 1):
        group = groups == g
        sums = np.stack([values[group & (clusters == c), :4].sum(axis=0) for c in occupied])
        shuffled = flips @ sums[:, :, sites].reshape(len(occupied), -1)
        simulated.append(shuffled.reshape(-1, 4, len(sites)) / group.sum())
    null_maximum = xyz.soft.margins(np.stack(simulated, axis=1)).max(axis=1)
    decisions = []
    for i, bit in enumerate(sites):
        signal = observed[:, 0, bit]
        neighbor = observed[:, -1, bit]
        decisions.append(
            dict(
                axis="XYZ"[bit // 64],
                bit_lsb0=int(bit % 64),
                hypothesis=int(signal[0] < 0),
                halves_agree=bool(signal[0] * signal[1] > 0),
                nominal_halves=signal.tolist(),
                control_halves=observed[:, 1:4, bit].T.tolist(),
                next_carrier_halves=neighbor.tolist() if np.isfinite(neighbor).all() else None,
                margin=float(margins[i]),
            )
        )
    xyz.campaign_test(decisions, null_maximum, family)
    return decisions


def measure(reader, frames, family):
    from .payload import xyz

    used, values, original = reader.stack_evidence(frames, num_blocks=1)
    slots = [r["slot"] for r in used]
    folds = np.array([r["fold"] for r in used], dtype=int)
    if len(set(slots)) != len(slots) or not np.isin(folds, np.arange(FOLD_COUNT)).all():
        raise ValueError("Expected one synchronization fold per distinct physical frame")
    groups = folds % 2
    clusters = np.array(
        [int(r["sample_index"] * xyz.soft.NUM_BLOCKS / len(reader.samples)) for r in used],
        dtype=int,
    )
    decisions = assess(values, groups, clusters, family)
    return dict(
        used_epochs=len(used),
        excluded_for_control_windows=len(frames) - original,
        excluded_clipped=original - len(used),
        block_counts=np.bincount(clusters, minlength=xyz.soft.NUM_BLOCKS).tolist(),
        split=dict(method=METHOD, seed=FOLD_SEED, slot=slots, groups=groups.tolist()),
        tested_by_axis={a: sum(d["axis"] == a for d in decisions) for a in "XYZ"},
        passed=[d for d in decisions if d["passes"]],
        high_prefix_bits=xyz.soft.prefix_lengths(decisions),
        decisions=decisions,
    )
