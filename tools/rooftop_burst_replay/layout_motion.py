"""Compare alternate field placements with out-of-fold ECEF trajectories on the same RF cells."""

import numpy as np

from tools.rooftop_burst_replay import field_soft, layout_signature

ARMS = ("target", "following_symbol", "displaced_342us", "displaced_620us")
MID_BITS = sum(1 << bit for bit in range(20, 37))


def _encode(mask):
    return hex(int.from_bytes(np.packbits(mask, bitorder="little").tobytes(), "little"))


def compare(row, length, forecast):
    """The selector saw only even resource indices. Score the other parity at both placements."""
    if forecast is None or "sss_resources" not in row:
        return {}
    readers = np.stack((row["resources"], row["sss_resources"]))
    result = {}
    which = int(np.flatnonzero(length == layout_signature.LENGTHS)[0])
    indices = [layout_signature.D24, which]
    for axis, expected in zip(("x", "y"), forecast, strict=True):
        sites, factors = layout_signature.geometry(field_soft.RECORD_OFFSETS[axis])
        eligible = (expected != 0) & (sites[which] % 2 == 1)
        placements = readers[:, :, sites[indices]].astype(np.int16) * factors[indices]
        result[axis] = {}
        for arm, values in zip(ARMS, placements.transpose(1, 0, 2, 3), strict=True):
            measured = np.all(values != 0, axis=0) & eligible
            agree = np.all(np.sign(values) == expected, axis=0) & measured
            common = measured.all(axis=0)
            extra = measured[1] & ~measured[0]
            result[axis][arm] = dict(
                tested=_encode(common),
                fixed_24=_encode(common & agree[0]),
                proposed=_encode(common & agree[1]),
                additional_tested=_encode(extra),
                additional_agree=_encode(extra & agree[1]),
                forecast_ones=_encode((common | extra) & (expected < 0)),
            )
    return result


def attach(frames, metadata, forecasts):
    if not forecasts:
        return None
    counts = {
        axis: {
            arm: dict(tested=0, fixed_24=0, proposed=0, additional_tested=0, additional_agree=0)
            for arm in ARMS
        }
        for axis in ("x", "y")
    }
    matched = 0
    for frame in frames:
        slot = frame["slot"]
        evidence = compare(metadata[slot], frame["directory_bytes"], forecasts.get(slot))
        if not evidence:
            continue
        frame["motion_agreement"] = evidence
        matched += 1
        for axis in counts:
            for arm, totals in counts[axis].items():
                for name in totals:
                    totals[name] += (int(evidence[axis][arm][name], 16) & MID_BITS).bit_count()
    if not matched:
        return None
    return dict(
        frames=matched,
        bit_range_lsb0=[20, 36],
        counts=counts,
        method="three-random-held-curved-fits-two-rf-readers-v1",
        interpretation=(
            "Per-frame masks cover bits 0–63. Counts cover indices 20–36 inclusive. "
            "Both readers use the same IQ. Three fits excluding the held frame must agree. "
            "Tested uses nonzero joint and SSS-only signs at both placements on unused odd "
            "resources. Additional tested requires signs only at the proposed placement. "
            "Forecast ones is meaningful only under these masks. Agreement does not verify a word."
        ),
    )


def render(path, frames, clock):
    from matplotlib import pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from matplotlib.patches import Patch

    colors = ["#e5e7eb", "#83909f", "#c77637", "#2187a0", "#124453", "#9f8bba", "#774b9c"]
    labels = [
        "Untested",
        "Neither agrees",
        "Fixed only",
        "Proposed only",
        "Both agree",
        "Extra tested",
        "Extra agrees",
    ]
    rows = [f for f in frames if "motion_agreement" in f]
    fig, panels = plt.subplots(
        1,
        2,
        sharey=True,
        figsize=(12, max(3.4, min(9, 2.7 + 0.22 * len(rows)))),
        layout="constrained",
    )
    try:
        for ax, axis in zip(panels, ("x", "y"), strict=True):
            grid = np.zeros((len(rows), 64), dtype=int)
            for i, f in enumerate(rows):
                values = {k: int(v, 16) for k, v in f["motion_agreement"][axis]["target"].items()}
                for bit in range(64):
                    b = 1 << bit
                    if values["tested"] & b:
                        grid[i, 63 - bit] = (
                            1 + bool(values["fixed_24"] & b) + 2 * bool(values["proposed"] & b)
                        )
                    elif values["additional_tested"] & b:
                        grid[i, 63 - bit] = 5 + bool(values["additional_agree"] & b)
            ax.imshow(
                grid,
                cmap=ListedColormap(colors),
                norm=BoundaryNorm(np.arange(8) - 0.5, 7),
                aspect="auto",
                interpolation="nearest",
            )
            ax.set(
                title=f"ECEF {axis.upper()}",
                xticks=[0, 15, 31, 47, 63],
                xticklabels=["MSB 63", "48", "32", "16", "LSB 0"],
            )
        tick = np.unique(np.linspace(0, len(rows) - 1, min(len(rows), 12)).astype(int))
        panels[0].set(yticks=tick, yticklabels=[rows[i]["slot"] for i in tick], ylabel="Frame slot")
        fig.suptitle(f"Clock {clock} · two RF readouts compared with held motion predictions")
        fig.legend([Patch(color=c) for c in colors], labels, loc="outside lower center", ncols=7)
        fig.savefig(path, dpi=125)
    finally:
        plt.close(fig)
