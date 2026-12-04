"""Check nine changing X carriers excluded by the single-frame 32-byte grammar."""

from collections import Counter

import numpy as np

from tools.rooftop_burst_replay import field_soft, layout_motion, layout_signature


def geometry():
    sites, factors = layout_signature.geometry(field_soft.RECORD_OFFSETS["x"])
    pair = np.flatnonzero(np.isin(layout_signature.LENGTHS, (24, 32)))
    bits = np.arange(20, 37)
    unused = (sites[pair][:, bits] % 2 == 0).all(axis=0)
    bits = bits[unused]
    return bits, sites[pair][:, bits], factors[pair][:, bits]


BITS, SITES, FACTORS = geometry()


def read(four):
    """Two layouts by four placements by nine logical X bits. Zero denotes absent RF."""
    cells = four.real[:, SITES]
    signs = np.sign(np.where(np.isfinite(cells), cells, 0))
    return (signs * FACTORS).astype(np.int8).transpose(1, 0, 2)


def mask(values):
    return hex(sum(1 << int(i) for i in BITS[values]))


def compare(readers, expected, other):
    result = {}
    counts = {}
    for arm, name in enumerate(layout_motion.ARMS):
        pair = readers[:, :, arm]
        common = (pair != 0).all(axis=(0, 1)) & (expected != 0)
        agree = common & (pair == expected)
        both = agree.all(axis=0)
        match = both[1]
        alternatives = (other != 0).sum(axis=0)
        with_epoch = common & (alternatives > 0)
        n = np.maximum(alternatives, 1)
        proposed = pair[:, 1, :]
        wrong_both = ((other == proposed[0]) & (other == proposed[1]) & (other != 0)).sum(0) / n
        masks = dict(
            tested=common,
            fixed_24=both[0],
            proposed_32=match,
            joint_fixed_24=agree[0, 0],
            joint_proposed_32=agree[0, 1],
            forecast_ones=common & (expected < 0),
            wrong_epoch_tested=with_epoch,
            proper_epoch_matches=with_epoch & match,
        )
        totals = {k: int(v.sum()) for k, v in masks.items() if k != "forecast_ones"}
        totals["wrong_epoch_expected_matches"] = float(wrong_both[with_epoch].sum())
        counts[name] = totals
        result[name] = {k: mask(v) for k, v in masks.items()}
        result[name]["wrong_epoch_expected_matches"] = totals["wrong_epoch_expected_matches"]
    return result, counts


def attach(frames, selected, forecasts, fit):
    if not forecasts or not fit or "folds" not in fit:
        return None
    slots = fit["slot"]
    if len(forecasts) != len(slots) or any(slot not in forecasts for slot in slots):
        raise ValueError("grammar trajectory slot grid differs from held fits")
    folds = np.asarray(fit["folds"])
    if folds.shape != (3, len(slots)):
        raise ValueError("expected three assignments on the original fit slots")
    predictions = np.stack([forecasts[s][0, BITS] for s in slots])
    indices = {slot: i for i, slot in enumerate(slots)}
    clean = np.isin(slots, [r["slot"] for r in selected])
    totals = {arm: Counter() for arm in layout_motion.ARMS}
    source_groups = Counter()
    for frame, row in zip(frames, selected, strict=True):
        slot = frame["slot"]
        if frame["directory_bytes"] != 32 or slot not in indices or "grammar_sss_x" not in row:
            continue
        i = indices[slot]
        # Every alternate epoch must also have been excluded from all three fits for this slot.
        other = (folds == folds[:, i, None]).all(axis=0) & clean & (np.asarray(slots) != slot)
        readers = np.stack((read(row["grammar"]), row["grammar_sss_x"]))
        evidence, counts = compare(readers, predictions[i], predictions[other])
        if not counts["target"]["tested"]:
            continue
        frame["changing_x"] = dict(placements=evidence, other_held_epochs=int(other.sum()))
        source_groups[frame.get("comparison", "signature_unavailable")] += 1
        for arm in totals:
            totals[arm].update(counts[arm])
    if not source_groups:
        return None
    return dict(
        method="single-frame-d32-guarded-even-x-three-random-held-fits-v1",
        bit_indices_lsb0=BITS.tolist(),
        frames=sum(source_groups.values()),
        cross_frame_comparison=dict(source_groups),
        counts={k: dict(v) for k, v in totals.items()},
        geometry=fit.get("geometry_summary"),
        interpretation=(
            "Tested requires matching nonzero predictions across three random held-frame fits "
            "and measurable joint129 and SSS17 signs at both layouts. Fixed and proposed counts "
            "require both readers to agree with the trajectory. Wrong epochs average other "
            "comparable held-slot predictions per measured bit. All guards use the physical "
            "receiver passband. Agreement is conditional, with no independently verified word."
        ),
    )


def render(path, frames, clock):
    from matplotlib import pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from matplotlib.patches import Patch

    frames = [f for f in frames if "changing_x" in f]
    palette = ["#e5e7eb", "#83909f", "#c77637", "#2187a0", "#124453"]
    fig, axes = plt.subplots(
        1, 4, sharey=True, figsize=(11, min(9, 3.2 + 0.24 * len(frames))), layout="constrained"
    )
    try:
        for ax, arm, title in zip(
            axes,
            layout_motion.ARMS,
            ("Target", "Following symbol", "+342 µs", "+620 µs"),
            strict=True,
        ):
            values = np.zeros((len(frames), len(BITS)), int)
            for j, frame in enumerate(frames):
                d = frame["changing_x"]["placements"][arm]
                tested, fixed, proposed = (
                    int(d[k], 16) for k in ("tested", "fixed_24", "proposed_32")
                )
                for i, bit in enumerate(BITS[::-1].tolist()):
                    if tested & (1 << bit):
                        values[j, i] = 1 + ((fixed >> bit) & 1) + 2 * ((proposed >> bit) & 1)
            ax.imshow(
                values,
                cmap=ListedColormap(palette),
                norm=BoundaryNorm(np.arange(6) - 0.5, 5),
                aspect="auto",
                interpolation="nearest",
            )
            ax.set(title=title, xticks=[0, 4, 8], xticklabels=[36, 28, 20])
        ticks = np.unique(np.linspace(0, len(frames) - 1, min(12, len(frames))).astype(int))
        axes[0].set(
            yticks=ticks, yticklabels=[frames[t]["slot"] for t in ticks], ylabel="Frame slot"
        )
        fig.suptitle(
            f"Clock {clock} · held X signs on two RF readers\n"
            "Even X indices 36 through 20 · MSB 63 and LSB 0 outside view"
        )
        fig.legend(
            [Patch(color=c) for c in palette],
            ["Untested", "Neither agrees", "24 bytes only", "32 bytes only", "Both agree"],
            loc="outside lower center",
            ncols=5,
        )
        fig.savefig(path, dpi=125)
    finally:
        plt.close(fig)
