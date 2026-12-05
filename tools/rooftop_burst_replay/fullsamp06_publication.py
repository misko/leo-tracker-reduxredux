"""Publish recording-local held RF observations contributed by missing-fit fallback."""

import re

import numpy as np
from matplotlib.colors import ListedColormap
from matplotlib.figure import Figure
from matplotlib.patches import Patch

from .recovery_report import write

SCHEMA = "leo.rooftop-fullsamp06-fallback-evidence/v1"
SOURCES = ("original", "symmetric_fallback", "unavailable")
SIGN_COLORS = ("#e3e7eb", "#b34b28", "#087c71")
SOURCE_COLORS = ("#476080", "#087c71", "#adb5bd")


def _clock(clock):
    t = clock["trajectory"]
    slots, folds, times = clock["slot"], clock["fold"], clock["time_s"]
    sources = t["row_source"]
    if (
        len({len(slots), len(folds), len(times), len(sources)}) != 1
        or len(set(slots)) != len(slots)
        or not set(sources) <= set(SOURCES)
    ):
        raise ValueError("Invalid native frame roster for fallback evidence")
    totals = dict(
        zip(
            ("original_frames", "fallback_frames", "unavailable_frames"),
            (sources.count(name) for name in SOURCES),
            strict=True,
        )
    )
    rows = [i for i, source in enumerate(sources) if source == "symmetric_fallback"]
    held_rows = [i for i, source in enumerate(sources) if source != "unavailable"]
    if (
        rows != t["fallback_rows"]
        or held_rows != t["held_rows"]
        or any(t[k] != v for k, v in totals.items())
    ):
        raise ValueError("Fallback frames differ from trajectory provenance")
    xyz = np.ascontiguousarray(t["xyz_m"], dtype="<f8").reshape(-1, 3)
    if len(xyz) != len(held_rows) or not np.isfinite(xyz).all():
        raise ValueError("Selected trajectory differs from its held-frame roster")
    words = dict(zip(held_rows, xyz.view("<u8"), strict=True))
    tally = np.zeros((2, 3, 64), dtype=np.int64)
    frames = []
    for row, qualified, matched in zip(
        rows, t["fallback_target_qualified_hex"], t["fallback_target_matched_hex"], strict=True
    ):
        if any(
            len(values) != 3 or any(not re.fullmatch("[0-9a-f]{16}", word) for word in values)
            for values in (qualified, matched)
        ):
            raise ValueError("Invalid fallback XYZ masks")
        masks = np.array([[int(x, 16) for x in v] for v in (qualified, matched)], dtype="<u8")
        if np.any(masks[1] & ~masks[0]):
            raise ValueError("Matching signs must have qualified RF")
        tally += ((masks[..., None] >> np.arange(64, dtype="u8")) & 1).astype(np.int64)
        frames.append(
            dict(
                slot=slots[row],
                held_fold=folds[row],
                time_s=times[row],
                qualified_hex=qualified,
                matched_hex=matched,
                matched_ones_hex=[format(int(x), "016x") for x in masks[1] & words[row]],
            )
        )
    qualified, matched = (np.asarray(t[f"fallback_{k}_counts"]) for k in ("qualified", "matched"))
    if (
        qualified.shape != (4, 3, 64)
        or matched.shape != qualified.shape
        or np.any(matched < 0)
        or np.any(matched > qualified)
        or np.any(qualified > len(rows))
        or not np.array_equal(qualified[0], tally[0])
        or not np.array_equal(matched[0], tally[1])
    ):
        raise ValueError("Fallback bit counts differ from the held-frame masks")
    return dict(
        clock=clock["clock"],
        native_frames=len(slots),
        **totals,
        fallback=frames,
        qualified_counts=qualified.tolist(),
        matched_counts=matched.tolist(),
    )


def _bits(frames, axis, key):
    words = np.asarray([int(f[key][axis], 16) for f in frames], dtype="u8")
    return ((words[:, None] >> np.arange(63, -1, -1).astype("u8")) & 1).astype(np.uint8)


def _plot(path, recording, clocks, rows):
    figure = Figure(
        figsize=(12.8, max(2.8, 1.2 + sum(4 if c["fallback"] else 1.45 for c in rows))),
        layout="constrained",
    )
    figure.suptitle(
        f"FULLSAMP06 · {recording}\nTrajectory source and held RF signs on added frames",
        fontsize=15,
    )
    if not rows:
        ax = figure.subplots()
        ax.set_axis_off()
        ax.text(0.5, 0.5, "No acquired frame clock", ha="center", transform=ax.transAxes)
    else:
        layout = figure.add_gridspec(
            len(rows), 1, height_ratios=[4 if r["fallback"] else 1.45 for r in rows]
        )
        for i, (clock, row) in enumerate(zip(clocks, rows, strict=True)):
            frames = row["fallback"]
            grid = (
                layout[i].subgridspec(2, 3, height_ratios=(1, 3))
                if frames
                else layout[i].subgridspec(1, 3)
            )
            timeline = figure.add_subplot(grid[0, :])
            slots = np.asarray(clock["slot"])
            sources = np.asarray(clock["trajectory"]["row_source"], dtype=str)
            for k, key in enumerate(SOURCES):
                selected = slots[sources == key]
                timeline.scatter(
                    selected,
                    np.zeros(len(selected)),
                    marker="|",
                    s=65,
                    linewidths=1.15,
                    color=SOURCE_COLORS[k],
                )
            timeline.set(yticks=[], xlabel="Native frame slot", ylim=(-1, 1))
            if len(slots):
                timeline.set_xlim(float(min(slots)) - 0.6, float(max(slots)) + 0.6)
            timeline.set_title(
                f"Clock {row['clock']}   ·   Original {row['original_frames']}   ·   "
                f"Fallback +{row['fallback_frames']}   ·   Unavailable {row['unavailable_frames']}",
                fontsize=11,
                loc="left",
            )
            if not frames:
                continue
            # Each clock retains physical slots; consecutive image rows are fallback frames only.
            slots_added = [f["slot"] for f in frames]
            tick = np.unique(np.linspace(0, len(frames) - 1, min(5, len(frames)), dtype=int))
            for a, axis in enumerate("XYZ"):
                ax = figure.add_subplot(grid[1, a])

                ax.imshow(
                    _bits(frames, a, "qualified_hex") + _bits(frames, a, "matched_hex"),
                    interpolation="nearest",
                    aspect="auto",
                    vmin=0,
                    vmax=2,
                    cmap=ListedColormap(SIGN_COLORS),
                )
                ax.set_title(f"{axis} position", fontsize=10)
                ax.set_xticks(
                    [0, 15, 31, 47, 63], ["MSB 63", "48", "32", "16", "LSB 0"], fontsize=8
                )
                ax.set_yticks(tick, [str(slots_added[j]) for j in tick] if a == 0 else [])
                if a == 0:
                    ax.set_ylabel("Added frame slot", fontsize=9)
        text = ("Original", "Fallback", "Unavailable")
        handles = [
            Patch(color=c, label=label) for c, label in zip(SOURCE_COLORS, text, strict=True)
        ]
        if any(row["fallback"] for row in rows):
            handles.extend(
                Patch(color=color, label=label)
                for color, label in zip(
                    SIGN_COLORS, ("No qualified sign", "RF disagrees", "RF agrees"), strict=True
                )
            )
        figure.legend(handles=handles, loc="outside lower center", ncols=6, fontsize=9)
    figure.savefig(path, dpi=135)
    figure.clear()


def publish(output, recording, clocks):
    if any(clock["recording"] != recording for clock in clocks) or len(
        {c["clock"] for c in clocks}
    ) != len(clocks):
        raise ValueError("Invalid FULLSAMP06 evidence clock roster")
    rows = [_clock(clock) for clock in clocks]
    if any(c["placements"] != clocks[0]["placements"] for c in clocks):
        raise ValueError("Different RF placements across FULLSAMP06 clocks")
    report = dict(
        schema=SCHEMA,
        recording=recording,
        bit_order="LSB 0 through MSB 63",
        placements=clocks[0]["placements"] if clocks else [],
        clocks=rows,
    )
    write(output / "fullsamp06-fallback.json", report)
    _plot(output / "fullsamp06-fallback.png", recording, clocks, rows)
