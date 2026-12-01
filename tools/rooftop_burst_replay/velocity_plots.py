"""Render held-out evidence and fold stability for a single rooftop clock."""

import numpy as np
from matplotlib.figure import Figure
from matplotlib.ticker import PercentFormatter

from tools.rooftop_burst_replay.render import BLUE, GREY, ORANGE, TEAL, _empty, _recording_label
from tools.rooftop_burst_replay.velocity_prior import ALGORITHM_NAME


def _bits(title, caption, result):
    fig = Figure(figsize=(10, 6.3))
    fig.subplots_adjust(top=0.76, bottom=0.11, left=0.095, right=0.95, hspace=0.64)
    fig.suptitle(title, x=0.095, y=0.97, ha="left", fontsize=17, weight="bold")
    fig.text(0.095, 0.90, caption)
    panels = fig.subplots(2)
    for axis, panel in zip("XY", panels, strict=True):
        data = result["axes"][axis]
        agreement = np.asarray(data["primary_agreement"])
        supported = data["consensus_indices"]["supported"]
        changing = data["consensus_indices"]["changing"]
        bits = np.arange(64)
        panel.axvspan(-0.5, 36.5, color="#edf2f6", zorder=0)
        panel.plot(
            bits,
            agreement[1:].max(axis=0),
            ls="--",
            lw=1.1,
            color=GREY,
            label="Highest of three controls",
        )
        panel.plot(bits, agreement[0], color=BLUE, lw=1.3, label="Target sign agreement")
        panel.scatter(
            supported,
            agreement[0, supported],
            s=26,
            color=TEAL,
            zorder=3,
            label="Supported on every split",
        )
        panel.scatter(
            changing,
            agreement[0, changing],
            s=36,
            marker="D",
            color=ORANGE,
            zorder=4,
            label="Supported and changing",
        )
        panel.set(
            xlim=(63.5, -0.5),
            ylim=(-0.03, 1.03),
            yticks=(0, 0.5, 1),
            xticks=(63, 56, 48, 40, 36, 32, 24, 16, 8, 0),
            xticklabels=(
                f"{axis}63 (MSB)",
                "56",
                "48",
                "40",
                "36",
                "32",
                "24",
                "16",
                "8",
                f"{axis}0 (LSB)",
            ),
            ylabel="Held-out RF\nsign agreement",
        )
        panel.set_title(
            f"{axis} position   ·   {len(supported)}/64 supported   ·   {len(changing)} changing",
            loc="left",
            fontsize=11,
            weight="bold",
        )
        panel.yaxis.set_major_formatter(PercentFormatter(xmax=1))
        panel.grid(axis="y", color="#dce2e6", lw=0.7)
        panel.spines[["top", "right"]].set_visible(False)
    handles, labels = panels[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        ncols=2,
        frameon=False,
        loc="center left",
        bbox_to_anchor=(0.085, 0.84),
        fontsize=9,
    )
    fig.text(
        0.095,
        0.025,
        "Curves use the first random split. Markers require signed RF "
        "evidence across all three splits. Shading covers bits 36–0.",
        fontsize=9,
    )
    return fig


def _folds(title, caption, result):
    fig = Figure(figsize=(10, 5.2))
    fig.subplots_adjust(top=0.71, bottom=0.23, left=0.10, right=0.97, wspace=0.34)
    fig.suptitle(title, x=0.10, y=0.96, ha="left", fontsize=17, weight="bold")
    fig.text(0.10, 0.87, caption)
    panels = fig.subplots(1, 2)
    for axis, panel in zip("XY", panels, strict=True):
        data = result["axes"][axis]
        quality = data["quality"]
        v = np.asarray(data["fold_velocity_mps"])[:, :, 0]
        for offset, speeds, color, split in zip(
            (-0.14, 0, 0.14), v, (TEAL, ORANGE, BLUE), (1, 2, 3), strict=True
        ):
            panel.scatter(
                np.arange(1, 5) + offset,
                speeds,
                label=f"Split {split}",
                color=color,
                s=28,
                zorder=4,
            )
        for label, speed, style, color in (
            ("All-64 median", data["velocity_mps"], "-", "#202b36"),
            ("Local refinement", quality["local_mps"], ":", ORANGE),
            ("Upper-27 fit", data["published_velocity_mps"], "--", GREY),
        ):
            panel.axhline(speed, ls=style, color=color, lw=1.6, label=label)
        state = "quality checks passed" if quality["passes"] else "quality checks failed"
        panel.set_title(f"{axis} slope   ·   {state}", loc="left", fontsize=11, weight="bold")
        panel.set(
            xlim=(0.6, 4.4),
            xticks=(1, 2, 3, 4),
            xlabel="Held-out fold",
            ylabel="Earth-fixed slope (m/s)",
        )
        panel.ticklabel_format(axis="y", style="plain", useOffset=False)
        panel.grid(axis="y", color="#dce2e6", lw=0.7)
        panel.spines[["top", "right"]].set_visible(False)
        panel.text(
            0,
            -0.39,
            f"All-64 median {data['velocity_mps']:+,.1f} m/s\n"
            f"Range across 12 fits {quality['fold_span_mps']:,.1f} m/s",
            transform=panel.transAxes,
            fontsize=10,
        )
    handles, labels = panels[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        ncols=6,
        frameon=False,
        loc="center left",
        bbox_to_anchor=(0.085, 0.81),
        fontsize=9,
    )
    return fig


def render_velocity_prior(staging, source, number, result):
    """Publish both views for measured, insufficient-frame and no-clock reports."""
    prefix = "" if number is None else f"clock-{number:02d}-"
    caption = f"{ALGORITHM_NAME}   ·   {_recording_label(source)}"
    if result is not None:
        caption += f"   ·   Clock {number}   ·   {result['clean_frames']} clean frames"
    for name, title, render in (
        ("velocity-bits", "All 64 X and Y position bits", _bits),
        ("velocity-folds", "Velocity estimates across held-out folds", _folds),
    ):
        if result is None or result["status"] != "analyzed":
            reason = (
                result["reason"]
                if result is not None
                else "No periodic frame clock passed acquisition."
            )
            fig = _empty(title, f"{caption}\n{reason}")
        else:
            fig = render(title, caption, result)
        fig.savefig(
            staging / f"{prefix}{name}.png",
            dpi=145,
            metadata={"Title": f"{ALGORITHM_NAME} · {title}"},
        )
