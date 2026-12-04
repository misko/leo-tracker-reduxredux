"""Publish partial H2 input bits separately from complete reciprocal header words."""

import json

import numpy as np
from matplotlib.colors import ListedColormap
from matplotlib.figure import Figure
from matplotlib.patches import Patch

from . import allocation_header, header_fragments


def publish(staging, rows, slots, source, clock, channel, baseline):
    rows = sorted(rows, key=lambda r: r["slot"])
    if len(rows) != baseline["supported_words"] + baseline["structural_only"]:
        raise ValueError("Extra header candidates do not match the primary header gate")
    grid = np.zeros((slots, 3, 32), dtype=np.uint8)
    complete_bytes = []
    vetoed = 0
    for r in rows:
        for trial in r["blocks"]:
            block, mask, ones = trial["block"], trial["mask_lsb0"], trial["ones_lsb0"]
            if trial["controls"] and trial["target"]:
                vetoed += 1
            for bit in range(32):
                if mask & (1 << bit):
                    grid[r["slot"], block, bit] = 1 + ((ones >> bit) & 1)
            for byte in range(4):
                if ((mask >> (byte * 8)) & 255) == 255:
                    complete_bytes.append(
                        dict(
                            slot=r["slot"],
                            byte_offset=4 * block + byte,
                            value=(ones >> (8 * byte)) & 255,
                        )
                    )
    stem = f"clock-{clock:02d}-header-fragments"
    summary = dict(
        method="partial-h2-reciprocal-rank-v1",
        tested_frames=len(rows),
        frames_with_bits=int(grid.any(axis=(1, 2)).sum()),
        bits=int(np.count_nonzero(grid)),
        complete_bytes=len(complete_bytes),
        vetoed_blocks=vetoed,
        artifact=stem + ".json",
    )
    if grid.any():
        fig = Figure(figsize=(12, 5), constrained_layout=True)
        colors = ("#e9eef2", "#305782", "#dd862e")
        for b, ax in enumerate(fig.subplots(1, 3, sharey=True)):
            ax.imshow(
                grid[:, b, ::-1],
                aspect="auto",
                interpolation="nearest",
                vmin=0,
                vmax=2,
                cmap=ListedColormap(colors),
            )
            ax.set_xticks((0, 7, 15, 23, 31), ("31 MSB", "24", "16", "8", "0 LSB"))
            ax.set_title(f"Block {b} · wire bytes {4 * b}–{4 * b + 3}")
            ax.set_xlabel("Bit within block")
        fig.axes[0].set_ylabel("Frame slot")
        fig.suptitle(f"Clock {clock} · additional measured bits of the later header")
        fig.legend(
            handles=[
                Patch(color=c, label=t)
                for c, t in zip(colors, ("Unresolved", "Bit 0", "Bit 1"), strict=True)
            ],
            loc="outside lower center",
            ncols=3,
        )
        summary["plot"] = stem + ".png"
        fig.savefig(staging / summary["plot"], dpi=140)
    detail = dict(
        schema="leo.rooftop-header-fragments/v1",
        channel=channel,
        clock=clock,
        manifest_sha256=source["manifest_sha256"],
        iq_sha256=source["iq_sha256"],
        actual_if_hz=source["center_hz"],
        sample_rate_hz=source["sample_rate_hz"],
        baseline_artifact=baseline["artifact"],
        source_bits_lsb0=True,
        conditional_witness_tail=header_fragments.LEVEL,
        controls=[
            f"{time}/{arm}"
            for time in allocation_header.TIME_PLACEMENTS
            for arm in allocation_header.ARMS
            if (time, arm) != ("target", "target")
        ],
        crc_checked=False,
        measured_complete_bytes=complete_bytes,
        rows=rows,
        **summary,
    )
    (staging / summary["artifact"]).write_text(
        json.dumps(detail, separators=(",", ":"), allow_nan=False) + "\n"
    )
    return summary
