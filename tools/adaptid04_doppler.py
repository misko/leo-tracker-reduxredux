"""Overlay ID-preamble carrier offsets on edge pilots using the native sample counters."""

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path

from matplotlib.figure import Figure

from leo.scanner.adaptid04 import MIN_STARTS
from leo.storage.fast_scan import immutable_bytes, immutable_json
from tools.adaptid04_edges import PILOT_ALIAS_HZ, RATE, SAMPLES

PNG = "edge-id-doppler.png"
SOURCES = (
    "edge-lanes.csv",
    "native-visits.csv",
    "per-receiver-words.csv",
    "candidate-witnesses.csv",
)


def wrapped_khz(hz):
    return ((hz + PILOT_ALIAS_HZ / 2) % PILOT_ALIAS_HZ - PILOT_ALIAS_HZ / 2) / 1000


def csv_rows(folder, name):
    with (folder / name).open(newline="") as stream:
        return list(csv.DictReader(stream))


def observations(folder, candidates):
    visits = {int(r["visit"]): r for r in csv_rows(folder, "native-visits.csv")}
    origin = int(visits[0]["start"])
    duration = (int(visits[max(visits)]["end"]) - origin) / RATE

    def point(row, counter_name, freq_name, channel_name, role):
        visit, rx = int(row["visit"]), int(row["rx"])
        ch, counter = int(row[channel_name]), int(row[counter_name])
        v = visits[visit]
        if (
            rx not in (0, 1)
            or v["role"] != role
            or int(v["channel"]) != ch
            or int(v["start"]) != counter
            or int(v["end"]) - counter != SAMPLES
        ):
            raise ValueError(f"wrong native visit for {role} CFO {visit}/{rx}")
        hz = float(row[freq_name])
        if not math.isfinite(hz):
            raise ValueError("nonfinite CFO")
        return dict(
            visit=visit,
            rx=rx,
            ch=ch,
            t=(counter + SAMPLES / 2 - origin) / RATE,
            khz=wrapped_khz(hz),
            raw_hz=hz,
        )

    edges = {}
    for r in csv_rows(folder, "edge-lanes.csv"):
        if r["valid"] == "True" and int(r["admissible_peaks"]) > 0:
            p = point(r, "first_counter", "cfo_hz", "channel", "edge")
            edges[p["visit"], p["rx"]] = p

    def key(ch, word, visit, rx):
        return int(ch), int(word), int(visit), int(rx)

    repeats = {
        key(r["ch"], r["word"], r[side + "_visit"], r[side + "_rx"])
        for r in csv_rows(folder, "candidate-witnesses.csv")
        for side in ("first", "second")
    }
    held = {
        key(c["ch"], c["word"], w["visit"], w["rx"])
        for c in candidates
        for w in c["heldout_receiver_witnesses"]
    }
    ids = []
    for r in csv_rows(folder, "per-receiver-words.csv"):
        if r["excluded_quality"] == "True" or int(r["measured"] or 0) < MIN_STARTS:
            continue
        p = point(r, "counter", "measured_cfo_hz", "ch", "id")
        k = key(p["ch"], r["word"], p["visit"], p["rx"])
        ids.append(dict(p, word=k[1], held=k in held, repeat=k in repeats or k in held))
    extracted = {key(p["ch"], p["word"], p["visit"], p["rx"]) for p in ids if p["repeat"]}
    if extracted != repeats | held:
        raise ValueError("ID witness has no corresponding qualified receiver CFO")
    return edges, ids, duration


def overlay_png(folder: Path, run_id: str, candidates) -> bytes:
    edges, ids, duration = observations(folder, candidates)
    winner = max(
        candidates,
        key=lambda c: (c["heldout_visits"], c["visits"], c["peak_measured"]),
        default=None,
    )
    fig = Figure(figsize=(12, 9 if winner else 7.8))
    axes = list(fig.subplots(5 if winner else 4, 1, squeeze=False)[:, 0])
    fig.subplots_adjust(left=0.08, right=0.98, top=0.812, bottom=0.125, hspace=0.62)
    fig.suptitle(
        "Edge Doppler and ID-read CFO", fontsize=18, fontweight="bold", x=0.08, y=0.982, ha="left"
    )
    fig.text(0.08, 0.929, f"ADAPTID04   ·   {run_id}   ·   20 ms per tuning", fontsize=11)
    handles = {}

    def scatter(ax, pts, label, **kw):
        artist = ax.scatter([p["t"] for p in pts], [p["khz"] for p in pts], label=label, **kw)
        handles.setdefault(label, artist)

    def panel(ax, ch, limits, zoom_word=None):
        a, b = limits
        pilots = [p for p in edges.values() if p["ch"] == ch and a <= p["t"] <= b]
        estimates = [p for p in ids if p["ch"] == ch and a <= p["t"] <= b]
        witnesses = [
            p for p in estimates if p["repeat"] and (zoom_word is None or p["word"] == zoom_word)
        ]
        prior_keys = {(p["visit"] - 1, p["rx"]) for p in witnesses}
        for rx, color in ((0, "#30878e"), (1, "#6579aa")):
            scatter(
                ax,
                [p for p in pilots if p["rx"] == rx],
                f"Edge RX{rx}",
                c=color,
                s=8 if zoom_word is None else 14,
                alpha=0.58,
                linewidths=0,
            )
        scatter(
            ax,
            [p for p in estimates if not p["repeat"]],
            "ID preambles (≥4 starts)",
            c="#8f9095",
            marker="x",
            s=20,
            linewidths=0.95,
        )
        scatter(
            ax,
            [p for p in pilots if (p["visit"], p["rx"]) in prior_keys],
            "Preceding edge, same RX",
            facecolors="none",
            edgecolors="#2e4855",
            s=53,
            marker="o",
            linewidths=1,
        )
        scatter(
            ax,
            [p for p in witnesses if not p["held"]],
            "Repeated ID word",
            c="#e39716",
            edgecolors="#683e03",
            linewidths=0.7,
            marker="s",
            s=42,
        )
        scatter(
            ax,
            [p for p in witnesses if p["held"]],
            "Held-out ID match",
            c="#b5256e",
            edgecolors="#531434",
            marker="D",
            linewidths=0.7,
            s=57,
        )
        ax.set_xlim(a, b)
        ax.set_ylim(-118, 118)
        ax.set_yticks((-100, 0, 100))
        ax.tick_params(labelsize=9)
        ax.spines[["right", "top"]].set_visible(False)
        ax.grid(alpha=0.15)
        return witnesses

    for ch, ax in enumerate(axes[:4], 1):
        panel(ax, ch, (0, duration))
        words = sorted((c for c in candidates if c["ch"] == ch), key=lambda c: -c["visits"])
        text = "   ·   ".join(f"Word {c['word']} on {c['visits']} visits" for c in words[:3])
        if len(words) > 3:
            text += f"   ·   {len(words) - 3} additional words"
        text = text or "No repeated word"
        ax.set_title(f"Channel {ch}   ·   {text}", fontsize=10, loc="left")
        if ch < 4:
            ax.tick_params(labelbottom=False)
    if winner:
        ch, word = winner["ch"], winner["word"]
        group = [p for p in ids if (p["ch"], p["word"], p["repeat"]) == (ch, word, True)]
        times = [p["t"] for p in group]
        margin = max(1, (max(times) - min(times)) * 0.15)
        panel(axes[-1], ch, (max(0, min(times) - margin), min(duration, max(times) + margin)), word)
        axes[-1].set_title(
            f"Channel {ch} detail   ·   low-15 word {word}   ·   "
            f"{winner['visits']} visits, {winner['heldout_visits']} held-out",
            fontsize=10,
            loc="left",
            fontweight="bold",
        )
    axes[-1].set_xlabel("Time since first retained sample (s)")
    fig.supylabel("Received CFO, wrapped (kHz)", x=0.012, fontsize=11)
    fig.legend(
        handles.values(),
        handles.keys(),
        loc="upper left",
        bbox_to_anchor=(0.077, 0.915),
        frameon=False,
        ncols=3,
        fontsize=9,
        columnspacing=2,
    )
    fig.text(
        0.08,
        0.037,
        "Each ID marker shows the visit’s preamble CFO and is drawn at its midpoint. "
        "Rings mark a pilot on the preceding visit to that channel and receiver.\n"
        "Both tunings use the edge plot’s 227.27 kHz wrap interval. "
        "A ring indicates timing proximity; spacecraft association requires independent evidence.",
        fontsize=9,
        color="#394855",
    )
    with io.BytesIO() as out:
        fig.savefig(out, format="png", dpi=155)
        return out.getvalue()


def backfill(scan: Path):
    raw_report = (scan / "report.json").read_bytes()
    report = json.loads(raw_report)
    if (report.get("algorithm"), report["run_id"], report["status"]) != (
        "ADAPTID04",
        scan.name,
        "complete",
    ):
        raise ValueError("expected a completed ADAPTID04 publication")
    manifest_hash = hashlib.sha256((scan / "run.json").read_bytes()).hexdigest()
    if report["source_manifest_sha256"] != manifest_hash:
        raise ValueError("scan manifest changed")
    for name in SOURCES:
        if (
            hashlib.sha256((scan / name).read_bytes()).hexdigest()
            != report["artifact_sha256"][name]
        ):
            raise ValueError(f"published CFO evidence changed: {name}")
    if PNG in report["artifacts"]:
        if hashlib.sha256((scan / PNG).read_bytes()).hexdigest() != report["artifact_sha256"][PNG]:
            raise ValueError("published overlay changed")
        return
    content = overlay_png(scan, scan.name, report["native"]["id"]["candidates"])
    immutable_bytes(scan / PNG, content)
    immutable_json(
        scan / "edge-id-doppler.json",
        dict(
            schema="leo.adaptid04-edge-id-doppler/v1",
            run_id=scan.name,
            source_manifest_sha256=manifest_hash,
            report_sha256=hashlib.sha256(raw_report).hexdigest(),
            png_sha256=hashlib.sha256(content).hexdigest(),
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scan", type=Path)
    backfill(parser.parse_args().scan)
