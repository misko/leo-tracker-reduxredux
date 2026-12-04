"""Infer a constant binary64 prefix from random groups of other RF frames."""

import numpy as np

from . import xy_motion

AXIS_LIMIT_M = 7_200_000
SPEED_LIMIT_MPS = 8_000
METHOD = "random-held-speed-prefix-v1"


def combine_motion(motion, prefix):
    """Join held predictions by slot, retaining the origin of every sign and all conflicts."""
    if prefix.get("status") != "assessed":
        return {}, {}
    summary, rows = {}, {}
    for axis, model in motion.get("axes", {}).items():
        by_slot = {r["slot"]: r for r in prefix[axis]["rows"]}
        scores = []
        for slot, mask_hex, one_hex in zip(
            motion["slot"],
            model["curved_corroborated_mask_hex"],
            model["curved_one_bits_hex"],
            strict=True,
        ):
            m, v = int(mask_hex, 16), int(one_hex, 16)
            r = by_slot.get(slot)
            p = int(r["mask_lsb0"], 16) if r else 0
            w = int(r["value_lsb0"], 16) if r else 0
            conflicts = (v ^ w) & m & p
            prefix_only = p & ~m
            supported = (m | p) & ~conflicts
            scores.append(
                dict(
                    slot=int(slot),
                    curved_rf_mask=hex(m),
                    prefix_only_mask=hex(prefix_only),
                    conflict_mask=hex(conflicts),
                    consistent_mask=hex(supported),
                    one_bits=hex((v | w) & supported),
                )
            )
        rows[axis] = scores
        summary[axis] = dict(
            frames=len(scores),
            curved_rf=sum(int(r["curved_rf_mask"], 16).bit_count() for r in scores),
            prefix_only=sum(int(r["prefix_only_mask"], 16).bit_count() for r in scores),
            conflicts=sum(int(r["conflict_mask"], 16).bit_count() for r in scores),
            consistent=sum(int(r["consistent_mask"], 16).bit_count() for r in scores),
        )
    return summary, rows


def render_combined(path, rows, slots, clock, *, path_bits=()):
    """Show the source of a bit at its original frame slot."""
    if not any(
        int(r["prefix_only_mask"], 16) or int(r["conflict_mask"], 16)
        for group in rows.values()
        for r in group
    ):
        return False
    from matplotlib import pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from matplotlib.patches import Patch

    colors = ["#e4e9ed", "#1a7c73", "#5473b6", "#c25b23"]
    labels = [
        "No call",
        "Motion + both RF readouts",
        "Inferred from other frames only",
        "Conflict withheld",
    ]
    fig, axes = plt.subplots(1, 2, figsize=(10, 5.2), sharey=True)
    norm = BoundaryNorm(np.arange(5) - 0.5, len(colors))
    bits = np.arange(63, -1, -1).astype(np.uint64)
    for axis, name in zip(axes, "XY", strict=True):
        grid = np.zeros((slots, 64), dtype=np.uint8)
        for row in rows.get(name, []):
            for value, key in enumerate(("curved_rf_mask", "prefix_only_mask", "conflict_mask"), 1):
                mask = np.uint64(int(row[key], 16))
                grid[row["slot"], ((mask >> bits) & 1).astype(bool)] = value
        axis.imshow(
            grid, aspect="auto", interpolation="nearest", cmap=ListedColormap(colors), norm=norm
        )
        axis.set(
            title=f"ECEF {name}",
            xlabel="Binary64 bit index",
            xticks=(0, 15, 31, 47, 63),
            xticklabels=("63 MSB", "48", "32", "16", "0 LSB"),
        )
        axis.get_xticklabels()[0].set_ha("left")
        axis.get_xticklabels()[-1].set_ha("right")
    axes[0].set_ylabel("Frame slot")
    fig.suptitle(f"Clock {clock} · Source of each position bit", fontweight="bold")
    if path_bits:
        fig.text(
            0.5,
            0.91,
            f"Curved bits {path_bits[0]}–{path_bits[-1]}"
            " · hard decisions from the finest training trajectory",
            ha="center",
            fontsize=9,
        )
    fig.legend([Patch(color=c) for c in colors], labels, loc="lower center", ncols=2, frameon=False)
    fig.subplots_adjust(bottom=0.23, top=0.85, wspace=0.09)
    try:
        fig.savefig(path, dpi=140)
    finally:
        plt.close(fig)
    return True


def interval(word, low_bit):
    """Return the outer endpoints of an IEEE-754 prefix, accounting for negative values."""
    fill = (1 << low_bit) - 1
    values = np.asarray([word & ~fill, word | fill], dtype="<u8").view("<f8")
    return np.sort(values)


def infer(values, groups, duration):
    """Return a mask and word. All inputs are from random training groups only."""
    values, groups = np.asarray(values), np.asarray(groups)
    if values.ndim != 2 or values.shape != (len(groups), 64) or not np.isfinite(values).all():
        raise ValueError("Expected fully covered binary64 observations and a group per row")
    if not np.isfinite(duration) or not 0 < duration <= 0.201:
        raise ValueError("Expected a duration within one 200 ms burst")
    bounds = []
    for g in np.unique(groups):
        group = values[groups == g]
        if len(group) < 2:
            return 0, 0
        mean = np.mean(group, axis=0)
        # Use only consecutive credible high bits in this group. The 1/4
        # threshold uses bounded matched products; it is independent of labels.
        weak = np.flatnonzero(abs(mean) < 0.25)
        last = max(32, int(weak[-1]) + 1 if len(weak) else 0)
        if last > 51:
            return 0, 0
        word = int.from_bytes(np.packbits(mean < 0, bitorder="little").tobytes(), "little")
        a, b = interval(word, last)
        if not np.isfinite([a, b]).all() or a < -AXIS_LIMIT_M or b > AXIS_LIMIT_M:
            return 0, 0
        bounds.append((a, b))
    if len(bounds) < 2:
        return 0, 0
    # Every group supplies an uncertain position. The union tolerates different
    # cells in different groups; padding both ends allows motion across the burst.
    pad = duration * SPEED_LIMIT_MPS
    lo = min(a for a, _ in bounds) - pad
    hi = max(b for _, b in bounds) + pad
    if lo <= 0 <= hi:
        return 0, 0
    a, b = map(int, np.array([lo, hi], dtype="<f8").view("<u8"))
    n = (a ^ b).bit_length()
    mask = ((1 << 64) - 1) ^ ((1 << n) - 1)
    return mask, a & mask


def held_words(observations, folds, duration):
    """Intersect training-only prefixes across independent assignments of whole slots."""
    masks = np.full(len(observations), np.iinfo(np.uint64).max, dtype=np.uint64)
    words = np.zeros(len(observations), dtype=np.uint64)
    for j, groups in enumerate(folds):
        for fold in np.unique(groups):
            held = groups == fold
            mask, word = infer(observations[~held], groups[~held], duration)
            masks[held] &= np.uint64(mask)
            if j:
                # At the first conflicting high bit, drop it and all lower bits.
                different = (words[held] ^ np.uint64(word)) & masks[held]
                consistent = np.array(
                    [((1 << 64) - 1) ^ ((1 << int(v).bit_length()) - 1) for v in different],
                    dtype=np.uint64,
                )
                masks[held] &= consistent
            else:
                words[held] = word
    return masks, words & masks


def axis_rows(values, slots, folds, duration):
    """A wrong-placement prefix on a held row vetoes its entire inference."""
    masks, words = held_words(values[:, 0], folds, duration)
    veto = np.zeros(len(values), dtype=bool)
    control_frames = []
    for arm in range(1, 4):
        control, _ = held_words(values[:, arm], folds, duration)
        veto |= control != 0
        control_frames.append(int((control != 0).sum()))
    masks[veto] = 0
    words &= masks
    hard = np.packbits(values[:, 0] < 0, axis=1, bitorder="little").view("<u8").ravel()
    rows = [
        dict(
            slot=int(slot),
            mask_lsb0=hex(int(mask)),
            value_lsb0=hex(int(word)),
            differs_from_direct_lsb0=hex(int(delta)),
        )
        for slot, mask, word, delta in zip(slots, masks, words, (hard ^ words) & masks, strict=True)
    ]
    total = dict(
        frames_with_prefix=int((masks != 0).sum()),
        inferred_bit_frames=sum(int(v).bit_count() for v in masks),
        raw_disagreements=sum(int(v).bit_count() for v in ((hard ^ words) & masks)),
    )
    return total, dict(
        rows=rows, control_frames_with_prefix=control_frames, control_vetoed_rows=int(veto.sum())
    )


def assess(burst, clock, observed, layout_rows, duration, identified):
    """Assess the conditional 24-byte layout on disjoint, fully measured strict rows."""
    slots = np.asarray(observed["slot"], dtype=int)
    allowed = {
        row["slot"]
        for row in layout_rows
        if row["tier"] == "strict"
        and row["status"] in ("no_marker_support", "marker_candidate")
        and row.get("directory_bytes") in (None, 24)
        and len(row.get("control_offsets_samples", ())) == 2
    }
    keep = np.isin(slots, list(allowed))
    summary = dict(method=METHOD, status="needs_independent_id", frames=0, axes={})
    detail = dict(
        directory_bytes=24,
        axis_limit_m=AXIS_LIMIT_M,
        speed_limit_mps=SPEED_LIMIT_MPS,
        duration_s=duration,
        bit_order="lsb_first",
        split_seeds=list(xy_motion.SEEDS),
        controls=["following_symbol", "displaced_342us", "displaced_620us"],
    )
    if not identified:
        return summary, detail
    fields = {}
    for axis in "xy":
        values = observed["fields"][axis].copy()
        values[:, 1] = observed["prefix_following"][axis]
        keep &= np.isfinite(values).all(axis=(1, 2))
        fields[axis.upper()] = values
    slots = slots[keep]
    summary.update(status="no_eligible_rows", frames=len(slots))
    if len(slots) < 2 * xy_motion.FOLDS:
        return summary, detail
    folds = [xy_motion.frame_folds(burst, clock, slots, seed) for seed in xy_motion.SEEDS]
    summary["status"] = "assessed"
    detail["folds"] = [v.tolist() for v in folds]
    for axis, values in fields.items():
        counts, evidence = axis_rows(values[keep], slots, folds, duration)
        summary["axes"][axis] = counts
        detail[axis] = evidence
    return summary, detail
