"""Render the sample-counter record, monotonic host returns, and scheduled UTC brackets."""

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

SCIENCE = "#177872"
WITNESS = "#bc721f"
HOST = "#426386"


def cycle_rows_from_handoff(cycle_id, handoff):
    """Adapt verified scheduler handoff entries, preserving unrecorded slots as unknown."""
    if not re.fullmatch(r"\d{8}T\d{6}Z", cycle_id):
        raise ValueError("invalid rooftop cycle ID")
    return [
        dict(handoff[str(i)]["fields"], id=f"{cycle_id}-{i:02d}")
        for i in (1, 2, 3)
        if str(i) in handoff
    ]


def timeline_data(burst_dir, receipt, cycle_rows=()):
    """Use only the verified capture manifest and its provenance-bound UTC bracket."""
    burst_dir = Path(burst_dir)
    raw = (burst_dir / "capture.json").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != receipt["source_capture_sha256"] or receipt["verified"] is not True:
        raise ValueError("buffer timing requires the verified capture manifest")
    manifest = json.loads(raw)
    frames = manifest["frames"]
    count = receipt["frames"]
    rate = receipt["sample_rate_hz"]
    width = receipt["configuration"]["samples_per_frame"]
    origin = receipt["first_sample_sequence"]
    end = receipt["end_sample_sequence"]
    witness = receipt["witness"]
    if (
        (count, len(frames), rate, width) != (40, 41, 60_000_000, 1_500_000)
        or receipt["acquired_frames"] != len(frames)
        or end != origin + count * width
        or witness["first_sample_sequence"] != end
        or witness["buffer_sequence"] != receipt["first_buffer_sequence"] + count
        or receipt["missing_samples"] != 0
        or receipt["gap_boundaries"] != 0
    ):
        raise ValueError(
            "buffer timeline requires the contiguous 40-refill science and endpoint witness"
        )
    plotted_hashes = [f["iq_sha256"] for f in frames]
    if plotted_hashes != [*receipt["iq_sha256"], witness["iq_sha256"]]:
        raise ValueError("host refill order differs from verified IQ order")
    arm = manifest["arm_monotonic_ns"]
    opened = manifest["open_returned_monotonic_ns"]
    close = manifest["buffer_closed_monotonic_ns"]
    context_close = manifest["context_closed_monotonic_ns"]
    returns = [f["returned_monotonic_ns"] for f in frames]
    copies = [f["host_copy_finished_monotonic_ns"] for f in frames]
    if not arm <= opened <= close <= context_close or any(
        not prior <= returned <= copied <= close
        for prior, returned, copied in zip([opened, *copies[:-1]], returns, copies, strict=True)
    ):
        raise ValueError("host refill events are out of order")

    bracket_file = burst_dir / "host-utc-bracket.json"
    own = None
    if bracket_file.exists():
        bracket = json.loads(bracket_file.read_bytes())
        if bracket["source_capture_sha256"] != digest:
            raise ValueError("host UTC bracket belongs to a different recording")
        own = dict(
            id=burst_dir.name,
            capture_manifest_sha256=digest,
            before_arm_utc_ns=bracket["before_arm_utc_ns"],
            after_acquisition_close_utc_ns=bracket["after_acquisition_close_utc_ns"],
        )
    peers = {
        r["id"]: r
        for r in cycle_rows
        if r.get("before_arm_utc_ns") is not None
        and r.get("after_acquisition_close_utc_ns") is not None
    }
    if burst_dir.name in peers:
        peer = peers[burst_dir.name]
        if peer.get("capture_manifest_sha256") != digest or (
            own
            and any(
                peer[k] != own[k] for k in ("before_arm_utc_ns", "after_acquisition_close_utc_ns")
            )
        ):
            raise ValueError("scheduled timing disagrees with current verified capture")
    elif own:
        peers[burst_dir.name] = own
    rows = sorted(peers.values(), key=lambda r: r["before_arm_utc_ns"])
    # An older cycle is context. Keep its most recent bracket to show the inter-cycle wait.
    current_cycle = burst_dir.name[:-3]
    older = [r for r in rows if r["id"][:-3] != current_cycle]
    current = [r for r in rows if r["id"][:-3] == current_cycle]
    rows = [*older[-1:], *current] if current else []
    for r in rows:
        if r["after_acquisition_close_utc_ns"] <= r["before_arm_utc_ns"]:
            raise ValueError("negative or empty host UTC bracket")
    return dict(
        name=burst_dir.name,
        rate=rate,
        width=width,
        count=count,
        origin=origin,
        endpoint=end,
        first_sequence=receipt["first_buffer_sequence"],
        returned_s=(np.asarray(returns, dtype="int64") - arm) / 1e9,
        copy_ms=(np.asarray(copies, dtype="int64") - np.asarray(returns, dtype="int64")) / 1e6,
        dma_close_s=(close - arm) / 1e9,
        bracket_rows=rows,
    )


def render(path, data):
    count = data["count"]
    width_ms = 1e3 * data["width"] / data["rate"]
    n = np.arange(count + 1)
    colors = [SCIENCE] * count + [WITNESS]
    fig, (rf, transfer, cycle) = plt.subplots(
        3,
        1,
        figsize=(10.6, 7.1),
        gridspec_kw={"height_ratios": [1.0, 1.5, 1.6]},
        layout="constrained",
    )
    try:
        fig.suptitle(f"Receiver buffer timeline · {data['name']}", fontsize=16, fontweight="bold")
        rf.barh(
            np.zeros(count + 1),
            width_ms,
            left=n * width_ms,
            color=colors,
            height=0.3,
            edgecolor="white",
            linewidth=0.7,
        )
        rf.set_xlim(0, (count + 1) * width_ms)
        rf.set_ylim(-0.3, 0.35)
        rf.set_yticks([])
        rf.set_xlabel(f"Milliseconds from first hardware sample {data['origin']:,}")
        rf.set_title(
            f"Hardware counters · {count} science refills × {width_ms:g} ms"
            f"    |    Witness {count} begins at {count * width_ms:g} ms",
            loc="left",
            fontsize=11,
        )
        rf.text(
            0.015,
            0.51,
            "Science IQ · 0 missing samples",
            transform=rf.transAxes,
            color="white",
            va="center",
            fontweight="bold",
            fontsize=9,
        )
        transfer.vlines(data["returned_s"], 0, n, colors=colors, alpha=0.16, linewidth=1)
        transfer.scatter(data["returned_s"], n, c=colors, s=18)
        transfer.axvline(data["dma_close_s"], ls="--", color=HOST, lw=1)
        transfer.set_xlim(0, data["dma_close_s"] * 1.02)
        transfer.set_ylim(-2, count + 3)
        transfer.set_yticks([0, 10, 20, 30, 40])
        transfer.set_title("Host returns · monotonic time from arm", loc="left", fontsize=11)
        transfer.set_xlabel("Seconds from arm")
        transfer.set_ylabel("Refill index")
        transfer.text(
            0.01,
            0.92,
            f"Median host copy {np.median(data['copy_ms']):.2f} ms"
            f"   ·   DMA closed {data['dma_close_s']:.3f} s",
            transform=transfer.transAxes,
            va="top",
            fontsize=9,
        )

        rows = data["bracket_rows"]
        cycle.set_title(
            "Scheduled windows · host UTC bracket from before arm to acquisition close",
            loc="left",
            fontsize=11,
        )
        if rows:
            start = rows[0]["before_arm_utc_ns"]
            lengths = [
                (r["after_acquisition_close_utc_ns"] - r["before_arm_utc_ns"]) / 1e9 for r in rows
            ]
            starts = [(r["before_arm_utc_ns"] - start) / 1e9 for r in rows]
            cols = [SCIENCE if r["id"] == data["name"] else HOST for r in rows]
            cycle.barh(np.arange(len(rows)), lengths, left=starts, color=cols, height=0.45)
            labels = []
            for i, r in enumerate(rows):
                label = r["id"][9:] if re.fullmatch(r"\d{8}T\d{6}Z-\d{2}", r["id"]) else r["id"]
                if i:
                    gap = (
                        r["before_arm_utc_ns"] - rows[i - 1]["after_acquisition_close_utc_ns"]
                    ) / 1e9
                    label += f"   gap ≥ {gap:.2f} s" if gap >= 0 else "   brackets overlap"
                labels.append(label)
            cycle.set_yticks(np.arange(len(rows)), labels, fontsize=9)
            cycle.invert_yaxis()
            utc = datetime.fromtimestamp(start // 10**9, tz=UTC).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            ms = (start % 10**9) // 10**6
            cycle.set_xlabel(
                f"Seconds from {utc}.{ms:03d} UTC · gaps measured between host brackets"
            )
            cycle.grid(True, axis="x", alpha=0.17)
        else:
            cycle.set_axis_off()
            cycle.text(
                0,
                0.55,
                "Host UTC bracket unavailable for this recording",
                transform=cycle.transAxes,
            )
        fig.savefig(path, dpi=125)
    finally:
        plt.close(fig)


def publish(output_dir, burst_dir, receipt, *, cycle_rows=()):
    """Write the PNG alongside the full report before the caller seals its artifact inventory."""
    path = Path(output_dir) / "buffer-timeline.png"
    render(path, timeline_data(burst_dir, receipt, cycle_rows))
    return path
