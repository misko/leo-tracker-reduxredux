"""Replay sealed ADAPTID04 native scans and publish per-visit low-15 word evidence."""

import argparse
import csv
import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np

from leo.acquisition.adaptive_id import frequencies
from leo.scanner import adaptid04 as ids
from leo.scanner.adaptive_id_evidence import SOURCES_SHA256, load_reader
from leo.storage.short_window import ShortWindowReader

LANE_FIELDS = (
    "visit",
    "ch",
    "rx",
    "counter",
    "session",
    "power_dbfs",
    "clipped",
    "out_of_range",
    "excluded_quality",
    "quality_flags",
    "discovery",
    "word",
    "wrong",
    "proposals",
    "measured",
    "slots",
    "mode",
    "sync_quality",
    "measured_cfo_hz",
    "ctrl_minus2",
    "ctrl_plus2",
    "ctrl_time",
    "wrong_minus2",
    "wrong_plus2",
    "wrong_time",
)
WITNESS_FIELDS = (
    "ch",
    "word",
    "first_visit",
    "second_visit",
    "first_rx",
    "second_rx",
    "first_counter",
    "second_counter",
    "first_starts",
    "second_starts",
    "first_cfo_hz",
    "second_cfo_hz",
)
CANDIDATE_FIELDS = (
    "ch",
    "word",
    "visits",
    "discovery_visits",
    "heldout_visits",
    "witness_pairs",
    "first_visit",
    "last_visit",
    "peak_measured",
)


def score_segment(segment, session, targets):
    reader = ShortWindowReader(segment)
    if tuple(reader.manifest.receiver_ids) != (0, 1):
        raise ValueError("expected both receiver lanes in RX0, RX1 order")
    rows = []
    visits = []
    for window in reader.windows():
        index = window.index
        acquisition = index.acquisition
        meta = json.loads(acquisition["retune_receipt"])
        slot, visit = meta["target"], meta["visit"]
        ch, role = 1 + slot // 2, ("edge", "id")[slot % 2]
        if not (
            meta["session"] == session
            and meta["protocol_version"] == 5
            and slot == visit % 8
            and meta["frequency_hz"] == acquisition["actual_if_center_hz"]
            and abs(meta["frequency_hz"] - targets[ch][role]) <= 20
            and meta["source_rate_hz"] == ids.RATE
            and meta["analog_bandwidth_hz"] == ids.WIDTH
            and meta["valid_end"] - meta["valid_start"] == ids.LENGTH
            and acquisition["complete"]
            and acquisition["global_visit"] == visit
            and acquisition["target_index"] == slot
            and window.samples.shape == (ids.LENGTH, 2, 2)
            and index.sample_count == ids.LENGTH
        ):
            raise ValueError(f"invalid ADAPTID04 native receipt at visit {visit}")
        visits.append((visit, meta["valid_start"], meta["valid_end"]))
        if role != "id":
            continue
        for rx, powers in enumerate(index.powers):
            if powers["receiver_id"] != rx:
                raise ValueError(f"receiver power order changed at visit {visit}")
            flags = list(powers["quality_flags"]) + list(acquisition["quality_flags"])
            row = dict(
                visit=visit,
                ch=ch,
                rx=rx,
                counter=meta["valid_start"],
                session=session,
                power_dbfs=powers["power_dbfs"],
                clipped=meta["adc12_clipping_components"][rx],
                out_of_range=meta["adc12_out_of_range_components"][rx],
                quality_flags=",".join(flags),
            )
            row["excluded_quality"] = bool(row["clipped"] or row["out_of_range"] or flags)
            if not row["excluded_quality"]:
                row.update(ids.score(np.ascontiguousarray(window.samples[:, rx, :])))
            rows.append(row)
    return visits, rows


def write_csv(path, fields, rows):
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def witness(a, b, field):
    row = dict(ch=a["ch"], word=a[field])
    for prefix, r in (("first", a), ("second", b)):
        row.update(
            {
                f"{prefix}_visit": r["visit"],
                f"{prefix}_rx": r["rx"],
                f"{prefix}_counter": r["counter"],
                f"{prefix}_starts": r["measured"],
                f"{prefix}_cfo_hz": r.get("measured_cfo_hz"),
            }
        )
    return row


def plot(path, scan_id, rows, evidence, nulls, candidates, origin):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(13, 8), layout="constrained")
    FigureCanvasAgg(fig)
    axes = fig.subplots(4, 1, sharex=True)
    held = {
        (c["ch"], c["word"], w["visit"], w["rx"])
        for c in candidates
        for w in c["heldout_receiver_witnesses"]
    }
    for ch, ax in enumerate(axes, 1):
        usable = [r for r in rows if r["ch"] == ch and r.get("measured", 0)]
        for rx, marker, color in ((0, "o", "#8299a7"), (1, "+", "#719079")):
            lane = [r for r in usable if r["rx"] == rx]
            ax.scatter(
                [(r["counter"] - origin) / ids.RATE for r in lane],
                [r["measured"] for r in lane],
                c=color,
                marker=marker,
                s=11,
                alpha=0.55,
                label=f"RX{rx}",
            )
        for pairs, color, marker, label in (
            (evidence, "#ab471f", "o", "Repeated word"),
            (nulls, "#8b589e", "x", "Wrong-symbol repeat"),
        ):
            points = {(r["counter"], r["measured"]) for p in pairs for r in p if r["ch"] == ch}
            ax.scatter(
                [(t - origin) / ids.RATE for t, _ in points],
                [m for _, m in points],
                c=color,
                marker=marker,
                s=33,
                label=label,
            )
        confirmed = [r for r in usable if (ch, r["word"], r["visit"], r["rx"]) in held]
        ax.scatter(
            [(r["counter"] - origin) / ids.RATE for r in confirmed],
            [r["measured"] for r in confirmed],
            s=60,
            marker="D",
            facecolors="none",
            edgecolors="#203e78",
            label="Held-out visit",
        )
        words = ", ".join(str(c["word"]) for c in candidates if c["ch"] == ch)
        if words:
            ax.text(0.005, 0.92, f"Candidate {words}", transform=ax.transAxes, va="top")
        ax.set_ylabel(f"CH{ch}\nstarts / visit")
        ax.set_ylim(-0.3, 15.5)
        ax.axhline(ids.MIN_STARTS, ls="--", lw=0.8, color=".45")
    axes[0].legend(ncol=5, fontsize=8, loc="upper right")
    axes[-1].set_xlabel("Seconds since first science sample")
    fig.suptitle(f"ADAPTID04 measured preambles and independent ID visits\n{scan_id}")
    fig.savefig(path, dpi=145)


def summarize(scan_id, output, rows, origin):
    rows = sorted(rows, key=lambda r: (r["visit"], r["rx"]))
    discovery = ids.discovery_visits(rows)
    for row in rows:
        row["discovery"] = row["visit"] in discovery
    by_channel = {}
    evidence, nulls, candidates = [], [], []
    for ch in range(1, 5):
        part = [r for r in rows if r["ch"] == ch]
        words, pairs = ids.candidate_summary(part, "word", discovery)
        wrong, wrong_pairs = ids.candidate_summary(part, "wrong", discovery)
        evidence.extend(pairs)
        nulls.extend(wrong_pairs)
        candidates.extend(words)
        by_channel[str(ch)] = dict(
            id_visits=len({r["visit"] for r in part}),
            id_rx_windows=len(part),
            measured_starts=sum(r.get("measured", 0) for r in part),
            rx_windows_four_starts=sum(r.get("measured", 0) >= ids.MIN_STARTS for r in part),
            rx_windows_eight_starts=sum(r.get("measured", 0) >= 8 for r in part),
            quality_excluded=sum(bool(r.get("excluded_quality")) for r in part),
            strict_id_count=0,
            candidates=words,
            repeated_candidate_count=len(words),
            heldout_candidate_count=sum(1 for w in words if w["heldout_visits"]),
            wrong_symbol_candidates=wrong,
            wrong_repeated_candidate_count=len(wrong),
            wrong_heldout_candidate_count=sum(1 for w in wrong if w["heldout_visits"]),
        )
    totals = {
        field: sum(ch[field] for ch in by_channel.values())
        for field in (
            "measured_starts",
            "quality_excluded",
            "rx_windows_four_starts",
            "rx_windows_eight_starts",
            "strict_id_count",
            "repeated_candidate_count",
            "heldout_candidate_count",
            "wrong_repeated_candidate_count",
            "wrong_heldout_candidate_count",
        )
    }
    result = dict(
        algorithm="ADAPTID04",
        schema_version=1,
        scan=scan_id,
        **totals,
        n_id_visits=len({r["visit"] for r in rows}),
        n_id_receiver_windows=len(rows),
        discovery_visits=len(discovery),
        seed=ids.SPLIT_SEED,
        candidates=candidates,
        by_channel=by_channel,
        reader_sources_sha256=SOURCES_SHA256,
        policy="Two same-channel physical visits within 30 s, each with >=4 measured preambles. "
        "60% random discovery visits per channel. A held-out confirmation requires two "
        "matching discovery visits and a disjoint matching visit within 30 s of either.",
        controls="Wrong OFDM symbol, -2/+2 carriers and +3200 samples. Paired wrong placements "
        "must disagree with the candidate and with one another across visits. The "
        "wrong-symbol pipeline applies the same tests with expected and wrong swapped.",
        qualification="Experimental low-15 RF words. The production strict ID reader requires "
        "16 frame slots. A 20 ms visit covers at most 15.",
    )
    write_csv(output / "per-receiver-words.csv", LANE_FIELDS, rows)
    write_csv(
        output / "candidate-witnesses.csv",
        WITNESS_FIELDS,
        (witness(a, b, "word") for a, b in evidence),
    )
    write_csv(
        output / "wrong-symbol-witnesses.csv",
        WITNESS_FIELDS,
        (witness(a, b, "wrong") for a, b in nulls),
    )
    write_csv(output / "candidate-words.csv", CANDIDATE_FIELDS, candidates)
    plot(output / "candidate-timing.png", scan_id, rows, evidence, nulls, candidates, origin)
    return result


def run(scan: Path, output: Path, workers: int = 4) -> dict:
    """Score sealed segments concurrently and return the same document published to disk."""
    if workers < 1:
        raise ValueError("workers must be positive")
    checkpoint = json.loads((scan / "run.json").read_bytes())
    terminal = checkpoint.get("device_terminal") or {}
    count = checkpoint["durable_windows"]
    if not (
        checkpoint["state"] == "stopped"
        and not checkpoint["fault"]
        and terminal
        and terminal["delivered"] == count == checkpoint["captured_windows"]
        and count > 0
        and not any(terminal[k] for k in ("error", "invalid", "skipped", "cancelled"))
    ):
        raise ValueError("ADAPTID04 requires a successful sealed native scan")
    segments = sorted(
        p.parent
        for p in scan.glob("*-segment-*/manifest.json")
        if not p.parent.name.startswith(".") and not p.parent.name.endswith(".partial")
    )
    if not segments or len(segments) != checkpoint["sealed_segments"]:
        raise ValueError("sealed segments differ from the native run receipt")
    load_reader()
    ids.templates()
    analyze = partial(
        score_segment, session=terminal["session"], targets=frequencies("1-4", "lower")
    )
    visits, rows = [], []
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for spans, scores in executor.map(analyze, segments):
            visits.extend(spans)
            rows.extend(scores)
    visits.sort()
    if (
        [v for v, _, _ in visits] != list(range(count))
        or any(b[1] < a[2] for a, b in zip(visits, visits[1:], strict=False))
        or sorted((r["visit"], r["rx"]) for r in rows)
        != [(v, rx) for v in range(1, count, 2) for rx in (0, 1)]
    ):
        raise ValueError("native physical visits or receiver evidence are missing or duplicated")
    output.mkdir(exist_ok=True, parents=True)
    result = summarize(checkpoint["run_id"], output, rows, visits[0][1])
    partial_file = output / "id-summary.json.partial"
    partial_file.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    partial_file.replace(output / "id-summary.json")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scan", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    summary = run(args.scan, args.output, args.workers)
    print(
        json.dumps(
            {
                k: summary[k]
                for k in (
                    "scan",
                    "n_id_visits",
                    "measured_starts",
                    "repeated_candidate_count",
                    "heldout_candidate_count",
                    "wrong_heldout_candidate_count",
                    "strict_id_count",
                )
            }
        )
    )
