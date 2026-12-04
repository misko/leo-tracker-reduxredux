"""Publish paired X/Y evidence from successive decoders on one continuous science view."""

import json

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import ListedColormap
from matplotlib.patches import Patch


def compare(baseline, primary, *, baseline_name="FULLSAMP02", candidate_name="FULLSAMP03"):
    pair = baseline_name, candidate_name
    if pair not in (
        ("FULLSAMP02", "FULLSAMP03"),
        ("FULLSAMP03", "FULLSAMP04"),
        ("FULLSAMP04", "FULLSAMP05"),
    ):
        raise ValueError("Unknown matched decoder pair")
    extended_timing = candidate_name == "FULLSAMP04"
    previous = {r["clock"]: r for r in baseline}
    if len(previous) != len(baseline) or sorted(previous) != sorted(r["clock"] for r in primary):
        raise ValueError("Decoder comparison requires identical frame clocks")
    clocks = []
    for row in primary:
        old = previous[row["clock"]]
        a, b = old["motion"], row["motion"]
        if extended_timing:
            valid_fit = a["eligible_frames"] <= b["eligible_frames"] and (
                a["status"] != "analyzed" or b["status"] == "analyzed"
            )
        else:
            valid_fit = a["eligible_frames"] == b["eligible_frames"] and a["status"] == b["status"]
        if not valid_fit or old["identity"]["id_word"] != row["identity"]["id_word"]:
            raise ValueError("Compared clocks must share acquisition, eligibility and identity")
        axes = {}
        for axis in "XY":
            earlier, current = (m["axes"].get(axis, {}) for m in (a, b))
            before, after = (
                set(s["supported_indices"]) if s else set() for s in (earlier, current)
            )
            if not (before | after) <= set(range(64)):
                raise ValueError("A compared X/Y bit index is outside its 64-bit word")
            axes[axis] = dict(
                baseline_bits=len(before),
                candidate_bits=len(after),
                shared_indices=sorted(before & after),
                added_indices=sorted(after - before),
                lost_indices=sorted(before - after),
                baseline_frame_bits=earlier["bit_frames"] if earlier else 0,
                candidate_frame_bits=current["bit_frames"] if current else 0,
            )
        clocks.append(
            dict(
                clock=row["clock"],
                id_word=row["identity"]["id_word"],
                status=b["status"],
                eligible_frames=b["eligible_frames"],
                axes=axes,
            )
        )
    return dict(
        schema="leo.rooftop-fullsamp-comparison/v1",
        view="full",
        baseline=baseline_name,
        candidate=candidate_name,
        status="analyzed"
        if any(c["status"] == "analyzed" for c in clocks)
        else "no_motion_fit"
        if clocks
        else "no_clock",
        clocks=clocks,
        bits_png="fullsamp-comparison.png",
        frames_png="fullsamp-frame-decisions.png",
        ledger="fullsamp-comparison.json",
    )


def _render(path, burst, comparison, *, bit_positions, window_ms):
    clocks = comparison["clocks"]
    baseline, candidate = comparison["baseline"], comparison["candidate"]
    title = (
        "Supported X and Y bit positions" if bit_positions else "Corroborated frame-bit decisions"
    )
    if candidate == "FULLSAMP05":
        title = "Retained motion fit · " + title
    if comparison["status"] != "analyzed":
        fig, ax = plt.subplots(figsize=(9, 2.2), layout="constrained")
        ax.set_axis_off()
        message = (
            "No full-window frame clock passed acquisition."
            if not clocks
            else f"No paired motion fit on the {len(clocks)} acquired frame clock(s)."
        )
        ax.text(0.5, 0.4, message, ha="center", va="center", transform=ax.transAxes)
    else:
        fig, axes = plt.subplots(
            1, 2, figsize=(10, 2.75 + 0.44 * len(clocks)), sharey=True, layout="constrained"
        )
        labels = [
            f"Clock {c['clock']}"
            + (f" · ID {c['id_word']}" if c["id_word"] is not None else "")
            + (
                f" · {c['eligible_frames']} frames"
                if c["status"] == "analyzed"
                else " · no motion fit"
            )
            for c in clocks
        ]
        y = np.arange(len(clocks))
        colors = ("#edf0f2", "#667f91", "#14827a", "#c6633e")
        for ax, name in zip(axes, "XY", strict=True):
            rows = [c["axes"][name] for c in clocks]
            ax.set_title(f"{name} position", loc="left", fontsize=11, weight="bold")
            if bit_positions:
                cells = np.zeros((len(rows), 64))
                for i, r in enumerate(rows):
                    for level, key in enumerate(
                        ("shared_indices", "added_indices", "lost_indices"), 1
                    ):
                        cells[i, r[key]] = level
                ax.imshow(
                    cells,
                    cmap=ListedColormap(colors),
                    vmin=0,
                    vmax=3,
                    aspect="auto",
                    interpolation="nearest",
                    origin="upper",
                )
                ax.set_xticks(
                    [63, 48, 32, 16, 0], ["MSB 63", "48", "32", "16", "LSB 0"], fontsize=9
                )
                ax.set_xlim(63.5, -0.5)
            else:
                for dy, k, color in (
                    (-0.18, "baseline", colors[1]),
                    (0.18, "candidate", colors[2]),
                ):
                    values = [r[f"{k}_frame_bits"] for r in rows]
                    bars = ax.barh(y + dy, values, height=0.32, color=color)
                    ax.bar_label(bars, [f"{v:,}" for v in values], padding=3, fontsize=8)
                peak = max(max(r["baseline_frame_bits"], r["candidate_frame_bits"]) for r in rows)
                ax.set_xlim(0, max(1, peak) * 1.3)
                ax.tick_params(axis="x", labelsize=8)
                ax.set_ylim(len(rows) - 0.5, -0.5)
            ax.set_yticks(y, labels, fontsize=9)
            ax.tick_params(axis="y", length=0)
            ax.spines[["top", "right"]].set_visible(False)
        legend = (
            list(
                zip(
                    colors,
                    [
                        "Unresolved",
                        "Both decoders",
                        f"Gained in {candidate}",
                        f"Lost in {candidate}",
                    ],
                    strict=True,
                )
            )
            if bit_positions
            else [(colors[1], baseline), (colors[2], candidate)]
        )
        fig.legend(
            handles=[Patch(color=color, label=label) for color, label in legend],
            loc="outside lower center",
            ncols=len(legend),
            frameon=False,
            fontsize=9,
        )
    heading = f"{title}\n{baseline} and {candidate} · {burst} · {window_ms} ms"
    fig.suptitle(heading, fontsize=12)
    try:
        fig.savefig(path, dpi=135, metadata={"Title": heading})
    finally:
        plt.close(fig)


def publish(
    stage,
    burst_name,
    baseline_clocks,
    primary_clocks,
    *,
    window_ms=400,
    baseline_name="FULLSAMP02",
    candidate_name="FULLSAMP03",
):
    result = compare(
        baseline_clocks, primary_clocks, baseline_name=baseline_name, candidate_name=candidate_name
    )
    for key, bit_positions in (("bits_png", True), ("frames_png", False)):
        _render(
            stage / result[key],
            burst_name,
            result,
            bit_positions=bit_positions,
            window_ms=window_ms,
        )
    (stage / result["ledger"]).write_text(json.dumps(result, allow_nan=False, indent=2) + "\n")
    return result
