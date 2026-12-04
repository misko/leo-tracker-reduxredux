"""Publish the primary 60 MS/s receiver decision for each strict frame clock."""

import json
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Patch

from tools.rooftop_burst_replay import (
    joint_id,
    layout_id,
    linear_carrier,
    motion_candidate,
    random_id,
)

ALGORITHM = "FULLSAMP02"


def render(path, burst, clocks, *, algorithm_name=ALGORITHM):
    title = f"{algorithm_name} · {burst}"
    if not clocks:
        fig, ax = plt.subplots(figsize=(8, 2), layout="constrained")
        ax.set_axis_off()
        ax.text(
            0.5,
            0.42,
            "No strict frame clock passed acquisition.",
            ha="center",
            transform=ax.transAxes,
        )
    else:
        height = 1.9 + 0.45 * len(clocks)
        fig, axes = plt.subplots(
            1,
            3,
            figsize=(13, height),
            gridspec_kw={"width_ratios": (1.25, 3, 3)},
            sharey=True,
        )
        fig.subplots_adjust(left=0.05, right=0.98, top=1 - 0.52 / height, bottom=0.62 / height)
        unknown, zero, one, supported, changing = (
            "#e6eaed",
            "#3f79ac",
            "#c35e25",
            "#468293",
            "#922e77",
        )
        for ax, field, width in zip(axes, ("ID", "X", "Y"), (16, 64, 64), strict=True):
            pixels = np.zeros((len(clocks), width), dtype=int)
            if field == "ID":
                colors = (unknown, zero, one)
                for i, row in enumerate(clocks):
                    ident = row["identity"]
                    mask, ones = (int(ident[key], 16) for key in ("id_mask", "id_ones"))
                    for bit in range(width):
                        if mask & (1 << bit):
                            pixels[i, bit] = 1 + ((ones >> bit) & 1)
            else:
                colors = (unknown, supported, changing)
                for i, row in enumerate(clocks):
                    axis = row["motion"]["axes"].get(field)
                    if axis:
                        pixels[i, axis["supported_indices"]] = 1
                        pixels[i, axis["changing_indices"]] = 2
            ax.imshow(
                pixels,
                aspect="auto",
                interpolation="nearest",
                cmap=ListedColormap(colors),
                norm=BoundaryNorm((-0.5, 0.5, 1.5, 2.5), 3),
            )
            ticks = [width - 1, 8, 0] if width == 16 else [63, 48, 32, 16, 0]
            ax.set_xticks(ticks, [f"{ticks[0]} MSB", *map(str, ticks[1:-1]), "0 LSB"])
            ax.set_xlim(width - 0.5, -0.5)
            ax.set_yticks(range(len(clocks)), [c["clock"] for c in clocks])
            ax.set_title(field)
        axes[0].set_ylabel("Frame clock")
        fig.legend(
            handles=[
                Patch(color=c, label=s)
                for c, s in (
                    (unknown, "Unresolved"),
                    (zero, "ID zero"),
                    (one, "ID one"),
                    (supported, "X/Y supported"),
                    (changing, "X/Y changing"),
                )
            ],
            loc="lower center",
            ncol=5,
            frameon=False,
            fontsize=9,
        )
    fig.suptitle(title)
    try:
        fig.savefig(path, dpi=125, metadata={"Title": title})
    finally:
        plt.close(fig)


def publish(staging, source, recovery, strict_count):
    rows = [
        {"clock": c["clock"], **c["fullsamp"]}
        for c in recovery["clocks"]
        if c["origin"] == "strict"
    ]
    if [r["clock"] for r in rows] != list(range(1, strict_count + 1)):
        raise ValueError("Primary receiver must account for every strict clock")
    measured = any(r["identity"]["id_bits"] or r["motion"]["axes"] for r in rows)
    result = dict(
        algorithm_name=ALGORITHM,
        status="measured" if measured else "insufficient_data" if rows else "no_clock",
        confirmed_ids=sorted(
            {r["identity"]["id_word"] for r in rows if r["identity"]["id_word"] is not None}
        ),
        clocks=rows,
        bits_png="fullsamp-bits.png",
    )
    render(staging / result["bits_png"], Path(source["path"]).name, rows)
    record = dict(
        schema="leo.rooftop-fullsamp/v1",
        manifest_sha256=source["manifest_sha256"],
        sample_rate_hz=source["sample_rate_hz"],
        timing=linear_carrier.METHOD,
        identity_methods=[random_id.METHOD, layout_id.METHOD, joint_id.METHOD],
        motion_method=motion_candidate.METHOD,
        reference_frame="ECEF",
        motion_epoch_seconds_from_burst_start=0.1,
        **result,
    )
    (staging / "fullsamp.json").write_text(json.dumps(record, allow_nan=False, indent=2) + "\n")
    return result
