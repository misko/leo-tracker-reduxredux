"""Plot one rooftop frame per row, with aligned spacecraft ID and X bit measurements."""

from pathlib import Path

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import BoundaryNorm, LinearSegmentedColormap, ListedColormap, Normalize
from matplotlib.figure import Figure
from matplotlib.patches import Patch

MODES = {
    "bits": (
        "Measured ID and X bits",
        "Color gives the bit favored by the received phase. "
        "Stronger color means a larger projection.",
    ),
    "held": (
        "Agreement with held-quarter ID and moving X",
        "Other quarters predict ID by consensus and fit X63–37. "
        "Predictions for X36–0 depend on numerical precision.",
    ),
    "static": (
        "Agreement with held-quarter bit consensus",
        "Each ID and X bit is predicted separately from its signed measurements "
        "in the other three quarters.",
    ),
    "external": (
        "Agreement with the ID and orbital references",
        "X is scored only where the causal orbital prediction keeps the same bit "
        "throughout the time bracket.",
    ),
    "random_static": (
        "Agreement with held-out bit consensus",
        "For each row, the other random frame groups vote on each ID and X bit.",
    ),
    "random_held": (
        "Agreement with held-out ID and moving X",
        "Other random frame groups predict ID by consensus and fit X63–37. "
        "X36–0 show extrapolated predictions.",
    ),
}
MISSING = "#bec4cb"
STATUS_COLORS = ("#eef0f2", "#cf8822", "#273f55")
SCORES = LinearSegmentedColormap.from_list(
    "signed_phase", ["#8b275a", "#fffefa", "#00675f"]
).with_extremes(bad=MISSING)
SCALE = Normalize(-1, 1)


def display_data(scores, accepted, eligible, mode):
    """Produce display cells and a per-slot status, preserving absent rows and missing values."""
    if mode not in MODES:
        raise ValueError(f"unsupported heatmap mode {mode!r}")
    scores = np.asarray(scores, dtype=float)
    accepted, eligible = np.asarray(accepted), np.asarray(eligible)
    if (
        accepted.ndim != 1
        or not len(accepted)
        or scores.shape != (len(accepted), 80)
        or eligible.shape != accepted.shape
    ):
        raise ValueError(f"expected {accepted.size} aligned frame slots and 80 bit columns")
    if accepted.dtype != np.bool_ or eligible.dtype != np.bool_ or np.any(eligible & ~accepted):
        raise ValueError("expected boolean masks with eligible frames contained in accepted frames")
    if np.any(np.isinf(scores)) or np.any(np.abs(scores[np.isfinite(scores)]) > 1 + 1e-6):
        raise ValueError("finite bit scores must be signed projections between -1 and 1")
    visible = accepted if mode == "bits" else eligible
    return np.ma.masked_invalid(np.where(visible[:, None], scores, np.nan)), (
        accepted.astype(np.int8) + eligible.astype(np.int8)
    )


def _bit_panels(id_axis, x_axis, values):
    for axis, cols, caption, bits, msb in (
        (id_axis, values[:, :16], "Spacecraft ID", [15, 12, 8, 4, 0], "MSB"),
        (
            x_axis,
            values[:, 16:],
            "Spacecraft X position",
            [63, 56, 48, 40, 32, 24, 16, 8, 0],
            "MSB (sign)",
        ),
    ):
        image = axis.imshow(
            cols, cmap=SCORES, norm=SCALE, interpolation="nearest", aspect="auto", origin="upper"
        )
        axis.set_xticks(cols.shape[1] - 1 - np.array(bits), bits)
        # The numbers remain centered under their exact carrier. Put the words on the
        # following line, directed into each panel to keep ID0 and X63 visibly distinct.
        for column, label, align in [(0, msb, "left"), (cols.shape[1] - 1, "LSB", "right")]:
            axis.annotate(
                label,
                xy=(column, 0),
                xycoords=axis.get_xaxis_transform(),
                xytext=(0, -18),
                textcoords="offset points",
                ha=align,
                va="top",
                fontsize=8.5,
                fontweight="bold",
                color="#324e60",
                annotation_clip=False,
            )
        axis.tick_params(axis="x", length=3, color="#53656c", labelsize=9)
        axis.tick_params(axis="y", left=False, labelleft=False)
        axis.spines[:].set_visible(False)
        axis.set_title(caption, fontsize=12, loc="left", pad=6, fontweight="bold", color="#253d4f")
    return image


def _scale(figure, image, position, mode):
    scale_axis = figure.add_axes(position)
    bar = figure.colorbar(image, cax=scale_axis, orientation="horizontal", ticks=[-1, 0, 1])
    labels = ("−1  favors 1", "0  weak", "+1  favors 0")
    if mode != "bits":
        labels = ("−1  disagrees", "0  weak", "+1  agrees")
    bar.ax.set_xticklabels(labels, fontsize=9)
    bar.ax.tick_params(length=2, pad=3)
    bar.outline.set_visible(False)
    bar.ax.set_title("Signed phase projection", fontsize=10, loc="left", pad=5)


def render(path, name, scores, accepted, eligible, *, mode):
    """Save a fixed-scale PNG. Columns run ID15..0 then X63..0, with positive raw scores for 0."""
    values, status = display_data(scores, accepted, eligible, mode)
    count = np.count_nonzero(status)
    common = np.count_nonzero(status == 2)
    title, description = MODES[mode]
    figure = Figure(figsize=(10.8, 6.7), facecolor="white")
    FigureCanvasAgg(figure)
    figure.text(0.068, 0.952, title, fontsize=19, fontweight="bold", va="top", color="#142b3c")
    figure.text(0.068, 0.9, name, fontsize=12.5, fontweight="bold", va="top", color="#324e60")
    figure.text(
        0.969,
        0.9,
        f"{count} detected   ·   {common} in common mask",
        ha="right",
        va="top",
        fontsize=10,
        color="#46555c",
    )
    figure.text(0.068, 0.859, description, fontsize=10, va="top", color="#46555c")
    # All three axes use identical vertical extents. Each data bit gets the same horizontal width.
    top, bottom = 0.77, 0.225
    stripe = figure.add_axes([0.078, bottom, 0.009, top - bottom])
    id_axis = figure.add_axes([0.099, bottom, 0.171, top - bottom], sharey=stripe)
    x_axis = figure.add_axes([0.288, bottom, 0.684, top - bottom], sharey=stripe)
    stripe.imshow(
        status[:, None],
        aspect="auto",
        interpolation="nearest",
        origin="upper",
        cmap=ListedColormap(STATUS_COLORS),
        norm=BoundaryNorm([-0.5, 0.5, 1.5, 2.5], 3),
    )
    ticks = [*range(0, len(accepted) - 1, 25), len(accepted) - 1]
    stripe.set(ylabel="Frame slot within 200 ms", xticks=[], yticks=ticks)
    stripe.tick_params(axis="y", length=0, pad=5, labelsize=9)
    stripe.yaxis.label.set_size(10)
    stripe.spines[:].set_visible(False)
    image = _bit_panels(id_axis, x_axis, values)
    if mode in ("held", "random_held"):
        x_axis.axvline(26.5, color="#233b47", linestyle=(0, (3, 3)), linewidth=0.8, alpha=0.9)
    _scale(figure, image, [0.10, 0.12, 0.47, 0.018], mode)
    figure.text(0.615, 0.168, "Frame status strip", va="top", fontsize=10)
    status_labels = ("No detected start", "Outside common mask", "In common mask")
    figure.legend(
        [Patch(facecolor=c) for c in STATUS_COLORS],
        status_labels,
        loc="upper left",
        bbox_to_anchor=(0.613, 0.147),
        frameon=False,
        fontsize=8.5,
        borderaxespad=0,
        handlelength=0.8,
        handletextpad=0.45,
        labelspacing=0.2,
    )
    missing_text = "Missing measurement" if mode == "bits" else "Missing measurement or reference"
    figure.legend(
        [Patch(facecolor=MISSING)],
        [missing_text],
        loc="lower left",
        bbox_to_anchor=(0.096, 0.024),
        frameon=False,
        fontsize=9,
        borderaxespad=0,
        handlelength=1.0,
        handletextpad=0.55,
    )
    path = Path(path)
    figure.savefig(path, dpi=160)
    figure.clear()
    return path


def render_overview(path, windows):
    """Render eligible frames in burst/slot order, using ID15..0 and X63..0 consensus scores."""
    blocks, labels = [], []
    for name, scores, eligible in windows:
        values, status = display_data(scores, eligible, eligible, "static")
        block = values[status == 2]
        if len(block):
            blocks.append(block)
            labels.append(f"{name}\n{len(block)} frames")
    if not blocks:
        raise ValueError("overview needs at least one eligible frame")
    values = np.ma.concatenate(blocks)
    edges = np.r_[0, np.cumsum([len(block) for block in blocks])]
    height = 2.65 + max(3.8, len(values) / 48)
    figure = Figure(figsize=(10.8, height), facecolor="white")
    FigureCanvasAgg(figure)
    figure.text(
        0.046,
        1 - 0.16 / height,
        "ID and X agreement across rooftop bursts",
        va="top",
        fontsize=20,
        fontweight="bold",
        color="#142b3c",
    )
    figure.text(
        0.046,
        1 - 0.57 / height,
        f"{len(values)} eligible frames   ·   {len(blocks)} bursts   ·   16 ID bits and 64 X bits",
        va="top",
        fontsize=12,
        fontweight="bold",
        color="#324e60",
    )
    figure.text(
        0.046,
        1 - 0.85 / height,
        "Each row is one frame, in time order within its burst. "
        "Each bit is compared with its consensus in the other three quarters.",
        va="top",
        fontsize=10,
        color="#46555c",
    )
    bottom, top = 1.02 / height, 1 - 1.70 / height
    id_axis = figure.add_axes([0.122, bottom, 0.167, top - bottom])
    x_axis = figure.add_axes([0.304, bottom, 0.668, top - bottom], sharey=id_axis)
    image = _bit_panels(id_axis, x_axis, values)
    id_axis.set_yticks((edges[:-1] + edges[1:] - 1) / 2, labels)
    id_axis.tick_params(axis="y", labelleft=True, length=0, pad=8, labelsize=10)
    figure.text(
        0.039, top + 0.08 / height, "Burst", fontsize=11, fontweight="bold", color="#253d4f"
    )
    for axis in (id_axis, x_axis):
        axis.tick_params(axis="x", top=True, labeltop=True)
        for end in edges[1:-1]:
            axis.axhline(end - 0.5, color="#263644", linewidth=0.5)
    _scale(figure, image, [0.122, 0.32 / height, 0.47, 0.075 / height], "static")
    figure.legend(
        [Patch(facecolor=MISSING)],
        ["Missing measurement or reference"],
        loc="center",
        bbox_to_anchor=(0.807, 0.35 / height),
        frameon=False,
        fontsize=10,
        handlelength=1,
        handletextpad=0.5,
    )
    path = Path(path)
    figure.savefig(path, dpi=160)
    figure.clear()
    return path
