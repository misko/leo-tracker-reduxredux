"""Measure native edge-pilot CFO and the cadence of the eight-slot hardware scan."""

import csv
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from matplotlib.figure import Figure

from leo.acquisition.adaptive_id import frequencies
from leo.scanner.adaptive_id_detection import PINS, detect_edge
from leo.storage.short_window import ShortWindowReader

RATE = 10_000_000
SAMPLES = 200_000
TARGETS = frequencies("1-4", "lower")
PILOT_ALIAS_HZ = 1 / 4.4e-6


def write_csv(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def read_segment(folder, session):
    reader = ShortWindowReader(folder)
    manifest = reader.manifest
    if manifest.status != "complete" or tuple(manifest.receiver_ids) != (0, 1):
        raise ValueError(f"incomplete dual receiver segment: {folder.name}")
    visits, lanes = [], []
    for window in reader.windows():
        index = window.index
        acq = index.acquisition
        r = json.loads(acq["retune_receipt"])
        visit = r["visit"]
        slot = visit % 8
        channel = slot // 2 + 1
        role = "id" if slot % 2 else "edge"
        hz = acq["actual_if_center_hz"]
        if not (
            r["session"] == session
            and acq["complete"]
            and r["protocol_version"] == 5
            and visit == acq["global_visit"]
            and slot == r["target"] == acq["target_index"]
            and acq["sample_start"] == r["valid_start"]
            and acq["sample_end"] == r["valid_end"]
            and r["valid_end"] - r["valid_start"] == index.sample_count == SAMPLES
            and r["source_rate_hz"] == RATE
            and r["analog_bandwidth_hz"] == 8_000_000
            and r["post_recall_guard_satisfied"]
            and r["observed_post_recall_guard_samples"] >= SAMPLES
            and r["frequency_hz"] == hz
            and abs(hz - TARGETS[channel][role]) <= 12
            and window.samples.shape == (SAMPLES, 2, 2)
        ):
            raise ValueError(f"unexpected counter, tuning or sample geometry at visit {visit}")
        visits.append(
            dict(
                visit=visit,
                slot=slot,
                channel=channel,
                role=role,
                actual_if_hz=hz,
                start=r["valid_start"],
                end=r["valid_end"],
                profile_crc32=r["profile_crc32"],
                clipped=sum(r["adc12_clipping_components"]),
                out_of_range=sum(r["adc12_out_of_range_components"]),
            )
        )
        if role == "edge":
            for rx in (0, 1):
                valid = not (
                    r["adc12_clipping_components"][rx]
                    or r["adc12_out_of_range_components"][rx]
                    or acq["quality_flags"]
                    or index.powers[rx]["quality_flags"]
                )
                hits = (
                    detect_edge(
                        window.samples[:, rx], channel=channel, edge="lower", actual_if_hz=hz
                    )["hits"]
                    if valid
                    else []
                )
                best = max(hits, key=lambda h: h["fractional_margin"], default={})
                lanes.append(
                    dict(
                        visit=visit,
                        channel=channel,
                        rx=rx,
                        first_counter=r["valid_start"],
                        actual_if_hz=hz,
                        valid=valid,
                        admissible_peaks=len(hits),
                        cfo_hz=best.get("tracking_cfo_hz"),
                        margin=best.get("fractional_margin"),
                        power_dbfs_ci16=index.powers[rx]["power_dbfs"],
                    )
                )
    return visits, lanes


def distribution(values):
    if not len(values):
        return {"n": 0, "median": None}
    p10, median, p90 = np.percentile(values, (10, 50, 90))
    return dict(n=len(values), p10=float(p10), median=float(median), p90=float(p90))


def edge_counts(rows):
    return dict(
        visits=len({r["visit"] for r in rows}),
        receiver_windows=len(rows),
        valid_receiver_windows=sum(r["valid"] for r in rows),
        passing_receiver_windows=sum(r["admissible_peaks"] > 0 for r in rows),
        passing_physical_visits=len({r["visit"] for r in rows if r["admissible_peaks"]}),
    )


def timing_stats(visits, run):
    count = run["durable_windows"]
    terminal = run["device_terminal"]
    if (
        not visits
        or [r["visit"] for r in visits] != list(range(count))
        or count != terminal["delivered"]
        or terminal["iq_bytes"] != count * SAMPLES * 8
    ):
        raise ValueError("native counter ledger disagrees with terminal")
    starts = np.asarray([r["start"] for r in visits])
    ends = np.asarray([r["end"] for r in visits])
    gaps = (starts[1:] - ends[:-1]) / (RATE / 1000)
    if np.any(gaps < 0):
        raise ValueError("native visits overlap or counters went backwards")
    span = float((ends[-1] - starts[0]) / RATE)
    revisits = {"edge": [], "id": []}
    targets = []
    for slot in range(8):
        by_slot = visits[slot::8]
        if len({r["profile_crc32"] for r in by_slot}) > 1:
            raise ValueError("native profile changed across repeated visits")
        deltas = np.diff(starts[slot::8]) / (RATE / 1000)
        role = "id" if slot % 2 else "edge"
        revisits[role].extend(deltas)
        targets.append(
            dict(
                channel=slot // 2 + 1,
                role=role,
                visits=len(by_slot),
                applied_hz=sorted({r["actual_if_hz"] for r in by_slot}),
                clipped_physical=sum(r["clipped"] > 0 for r in by_slot),
            )
        )
    return dict(
        span_s=span,
        visited=count,
        terminal=terminal,
        slots_per_role={"edge": (count + 1) // 2, "id": count // 2},
        complete_rounds=count // 8,
        retained_science_duty=count * SAMPLES / RATE / span,
        per_target=targets,
        same_target_revisit_ms={k: distribution(v) for k, v in revisits.items()},
        all_adjacent_end_to_start_gap_ms=distribution(gaps),
        transition_ms={
            "edge_end_to_id_start": distribution(gaps[::2]),
            "id_end_to_edge_start": distribution(gaps[1::2]),
        },
        clipped_components=sum(r["clipped"] for r in visits),
        out_of_range_components=sum(r["out_of_range"] for r in visits),
    )


def render(output, rows, visits, stats, channels):
    first = visits[0]["start"]
    figure = Figure(figsize=(11, 7), layout="constrained")
    axes = figure.subplots(4, sharex=True, sharey=True)
    for ch, ax in zip(TARGETS, axes, strict=True):
        for rx, color in ((0, "#097978"), (1, "#b24c31")):
            hits = [
                r for r in rows if r["channel"] == ch and r["rx"] == rx and r["admissible_peaks"]
            ]
            seconds = [(r["first_counter"] + SAMPLES / 2 - first) / RATE for r in hits]
            khz = [
                ((r["cfo_hz"] + PILOT_ALIAS_HZ / 2) % PILOT_ALIAS_HZ - PILOT_ALIAS_HZ / 2) / 1000
                for r in hits
            ]
            ax.scatter(seconds, khz, s=8, alpha=0.65, color=color, label=f"RX{rx}")
        passing = channels[str(ch)]["passing_receiver_windows"]
        ax.set_title(
            f"Channel {ch}    {passing} passing receiver windows",
            loc="left",
            fontsize=10,
        )
        ax.set_xlim(0, stats["span_s"])
        ax.set_ylim(-118, 118)
        ax.grid(alpha=0.17)
    axes[0].legend(ncol=2, loc="upper right", frameon=False)
    axes[-1].set_xlabel("Seconds since first retained sample")
    figure.supylabel("Wrapped pilot frequency offset (kHz)")
    figure.suptitle("ADAPTID04 · strongest passing edge pilot per receiver window")
    figure.savefig(output / "edge-doppler.png", dpi=155)

    figure = Figure(figsize=(10, 5), layout="constrained")
    ax_gap, ax_revisit = figure.subplots(2, sharex=True)
    starts = np.array([r["start"] for r in visits])
    t = (starts - first) / RATE
    for offset, role, color in ((0, "Edge", "#097978"), (1, "ID", "#b24c31")):
        successors = np.arange(offset + 1, len(visits), 2)
        ax_gap.scatter(
            t[successors],
            (starts[successors] - starts[successors - 1] - SAMPLES) / (RATE / 1000),
            s=3,
            alpha=0.6,
            color=color,
            label=f"After {role.lower()}",
        )
        same = np.arange(offset + 8, len(visits), 2)
        ax_revisit.scatter(
            t[same],
            (starts[same] - starts[same - 8]) / (RATE / 1000),
            s=3,
            alpha=0.6,
            color=color,
            label=role,
        )
    for ax in (ax_gap, ax_revisit):
        ax.legend(ncol=2, frameon=False)
        ax.grid(alpha=0.17)
    ax_gap.set_ylabel("Gap between dwells (ms)")
    ax_revisit.set_ylabel("Same-channel revisit (ms)")
    ax_revisit.set_xlabel("Seconds since first retained sample")
    figure.suptitle("ADAPTID04 · tuning cadence from sample counters")
    figure.savefig(output / "cadence.png", dpi=150)


def run_edges(scan: Path, output: Path, run, workers=4):
    segments = sorted(scan.glob(f"{run['run_id']}-segment-*/manifest.json"))
    if len(segments) != run["sealed_segments"]:
        raise ValueError("sealed segment count differs from the terminal manifest")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(
            pool.map(
                lambda path: read_segment(path.parent, run["device_terminal"]["session"]), segments
            )
        )
    visits = [v for part, _ in results for v in part]
    lanes = [r for _, part in results for r in part]
    stats = timing_stats(visits, run)
    channels = {str(ch): edge_counts([r for r in lanes if r["channel"] == ch]) for ch in TARGETS}
    write_csv(output / "edge-lanes.csv", lanes)
    write_csv(output / "native-visits.csv", visits)
    render(output, lanes, visits, stats, channels)
    return dict(total=edge_counts(lanes), channels=channels, receiver_algorithm_pins=PINS), stats
