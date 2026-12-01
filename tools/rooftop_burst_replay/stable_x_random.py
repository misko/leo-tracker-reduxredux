"""Cross-fit stable X signs using the same whole-frame partitions as the motion fit."""

import numpy as np

from tools.rooftop_burst_replay import stable_x, xy_motion

METHOD = "random-frame-stable-x-v1"
FAMILY_SEED = METHOD + "/maxT"


def infer_random(burst, number, slots, evidence, manifest, *, times, clock_count):
    """Report sustained signs that beat independently fitted placements in every held fold."""
    slots = np.asarray(slots)
    evidence = np.asarray(evidence)
    times = np.asarray(times, dtype=float)
    if (
        slots.ndim != 1
        or (slots.size and not np.issubdtype(slots.dtype, np.integer))
        or (slots < 0).any()
        or len(np.unique(slots)) != len(slots)
        or evidence.shape != (len(slots), len(stable_x.METHODS), len(stable_x.ARMS), 64)
        or times.shape != slots.shape
        or not np.all(np.isfinite(times) & (times >= 0) & (times < 0.2))
        or not np.isfinite(evidence).all()
        or clock_count < 1
    ):
        raise ValueError("Expected unique physical slots and aligned finite stable-X measurements")
    folds = [xy_motion.frame_folds(burst, number, slots, seed) for seed in xy_motion.SEEDS]
    blocks = xy_motion.frame_folds(burst, number, slots, FAMILY_SEED, groups=stable_x.BLOCKS)
    methods = {method: {arm: [] for arm in stable_x.ARMS} for method in stable_x.METHODS}
    result = dict(
        method=METHOD,
        burst=burst,
        clock=number,
        manifest_sha256=manifest,
        frames=len(slots),
        minimum_frames=xy_motion.MIN_FRAMES,
        slot=slots.tolist(),
        seeds=list(xy_motion.SEEDS),
        folds=[split.tolist() for split in folds],
        family_test=dict(
            seed=FAMILY_SEED,
            group=blocks.tolist(),
            noise_cluster=np.floor(times * stable_x.BLOCKS / 0.2).astype(int).tolist(),
            clocks=clock_count,
            method=(
                "Shared-sign maxT per placement. Use the larger p-value from random groups "
                "and adjacent-frame noise clusters, with Bonferroni across clocks."
            ),
        ),
        methods=methods,
    )
    if len(slots) < xy_motion.MIN_FRAMES:
        return dict(
            **result,
            status="insufficient_frames",
            reason=f"{len(slots)} clean frames; at least {xy_motion.MIN_FRAMES} required",
        )
    means = np.stack([evidence[blocks == b].mean(axis=0) for b in range(stable_x.BLOCKS)])
    # Nearby frames can share an RF disturbance even in different holdout folds.
    # Flip them together for the noise null only. All sign fits and held tests use folds.
    ordered = np.argsort(times)
    clustered, _ = stable_x.block_observations(times[ordered], evidence[ordered])
    p = np.maximum(stable_x.exact_family(means[None])[0], stable_x.exact_family(clustered[None])[0])
    adjusted_p = np.minimum(1, clock_count * p)
    for m, method in enumerate(stable_x.METHODS):
        observed = evidence[:, m]
        predictions = [xy_motion.free_signs(observed, split) for split in folds]
        evaluated = [
            xy_motion.evaluate(signs, observed, split)
            for signs, split in zip(predictions, folds, strict=True)
        ]
        calls = predictions[0][0]
        consistent = np.all(np.asarray(predictions) == calls, axis=(0, 1))
        accepted = (
            consistent
            & np.logical_and.reduce([e["supported"] for e in evaluated])
            & (adjusted_p[m] <= 0.05)
        )
        margin = np.minimum.reduce([e["weakest_fold_margin"] for e in evaluated])
        for a, arm in enumerate(stable_x.ARMS):
            methods[method][arm] = [
                dict(
                    bit=int(b),
                    value=int(calls[a, b] < 0),
                    weakest_held_margin=float(margin[a, b]),
                    family_p=float(adjusted_p[m, a, b]),
                )
                for b in np.flatnonzero(accepted[a])[::-1]
            ]
    return dict(**result, status="analyzed")
