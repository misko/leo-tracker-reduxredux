"""Replay one native Fastscan and seal its ADAPTID04 report for the station UI."""

import csv
import hashlib
import json
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from tools import adaptid04_doppler
from tools.adaptid04_edges import run_edges, write_csv
from tools.run_satellite_id_scan import write_json

ORIGINAL_PLOTS = ("edge-doppler.png", "candidate-timing.png", "cadence.png")
PLOTS = (adaptid04_doppler.PNG, *ORIGINAL_PLOTS)
DOWNLOADS = (
    "edge-lanes.csv",
    "native-visits.csv",
    "per-receiver-words.csv",
    "candidate-witnesses.csv",
    "edge-id-yield.csv",
)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def paired_counts(output):
    with (output / "edge-lanes.csv").open() as stream:
        edges = {(int(r["visit"]), int(r["rx"])): r for r in csv.DictReader(stream)}
    counts = {
        (ch, state): dict(channel=ch, edge=state, usable_pairs=0, measured=0, four_starts=0)
        for ch in range(1, 5)
        for state in ("matched", "quiet")
    }
    with (output / "per-receiver-words.csv").open() as stream:
        for r in csv.DictReader(stream):
            edge = edges[int(r["visit"]) - 1, int(r["rx"])]
            if int(edge["channel"]) != int(r["ch"]):
                raise ValueError("edge and ID windows have different channels")
            if edge["valid"] != "True" or r.get("excluded_quality") == "True":
                continue
            n = int(r["measured"])
            group = counts[int(r["ch"]), "matched" if int(edge["admissible_peaks"]) else "quiet"]
            group["usable_pairs"] += 1
            group["measured"] += n > 0
            group["four_starts"] += n >= 4
    write_csv(output / "edge-id-yield.csv", list(counts.values()))
    return list(counts.values())


def base_report(scan, manifest):
    match = re.fullmatch(r"adaptive-id-(\d{8}T\d{6}Z)-[a-f0-9]{8}", scan.name)
    if match is None or scan.name != manifest["run_id"]:
        raise ValueError("invalid scheduled adaptive scan identity")
    started = datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    return dict(
        schema="leo.adaptive-id-report/v3",
        run_id=scan.name,
        algorithm="ADAPTID04",
        started_at=started.isoformat(),
        bank="1-4",
        edge="lower",
        selection_mode="ordered",
        sample_rate_hz=10_000_000,
        rf_bandwidth_hz=8_000_000,
        gain_db=32,
        gain_mode="manual",
        receiver_ids=[0, 1],
        edge_ms=20,
        id_ms=20,
        source_manifest_sha256=sha(scan / "run.json"),
        status="failed",
        artifacts=[],
        downloads=[],
        artifact_sha256={},
        native=None,
        totals=dict(pairs=0, complete_pairs=0, measured_frames=0, ids=[], decoded_visits=0),
    )


def publish(scan: Path):
    from tools.adaptid04_ids import run as id_replay

    manifest = json.loads((scan / "run.json").read_bytes())
    report = base_report(scan, manifest)
    if (scan / "report.json").is_file():
        saved = json.loads((scan / "report.json").read_bytes())
        if (
            saved["run_id"] != scan.name
            or saved["source_manifest_sha256"] != report["source_manifest_sha256"]
            or saved["schema"] != report["schema"]
            or saved["algorithm"] != report["algorithm"]
        ):
            raise ValueError("published native report differs from its capture")
        complete = manifest["state"] == "stopped"
        if (
            manifest["state"] not in ("stopped", "failed")
            or saved["status"] != ("complete" if complete else "failed")
            or bool(saved["native"]) != complete
            or saved["artifacts"]
            not in ((list(PLOTS), list(ORIGINAL_PLOTS)) if complete else ([],))
            or saved["downloads"] != (list(DOWNLOADS) if complete else [])
        ):
            raise ValueError("published native inventory differs from its terminal status")
        names = saved["artifacts"] + saved["downloads"]
        if (
            set(names) != set(saved["artifact_sha256"])
            or any(n not in (*PLOTS, *DOWNLOADS) for n in names)
            or any(sha(scan / n) != saved["artifact_sha256"][n] for n in names)
        ):
            raise ValueError("published native artifact integrity mismatch")
        return saved
    terminal = manifest.get("device_terminal") or {}
    if manifest["state"] == "failed":
        report["error"] = manifest.get("fault") or "Native Fastscan acquisition failed."
    else:
        if (
            manifest["state"] != "stopped"
            or manifest["fault"]
            or not terminal
            or any(terminal[k] for k in ("error", "skipped", "invalid", "cancelled"))
            or not (
                terminal["planned"]
                == terminal["delivered"]
                == manifest["durable_windows"]
                == manifest["captured_windows"]
            )
        ):
            raise ValueError("native report requires a sealed lossless session")
        # Stage replay products outside the IQ session. report.json is the last file exposed.
        with tempfile.TemporaryDirectory(
            dir=scan.parent.parent, prefix=".adaptid04-analysis-"
        ) as temp:
            out = Path(temp)
            edge, timing = run_edges(scan, out, manifest)
            ids = id_replay(scan, out)
            if (
                ids["n_id_visits"] != timing["slots_per_role"]["id"]
                or ids["n_id_receiver_windows"] != 2 * ids["n_id_visits"]
            ):
                raise ValueError("ID replay count differs from hardware visit ledger")
            paired = paired_counts(out)
            (out / adaptid04_doppler.PNG).write_bytes(
                adaptid04_doppler.overlay_png(out, scan.name, ids["candidates"])
            )
            report.update(
                status="complete",
                artifacts=list(PLOTS),
                downloads=list(DOWNLOADS),
                native=dict(edge=edge, id=ids, timing=timing, edge_id_yield=paired),
            )
            report["totals"].update(
                pairs=ids["n_id_visits"],
                complete_pairs=ids["n_id_visits"],
                measured_frames=ids["measured_starts"],
            )
            for name in (*PLOTS, *DOWNLOADS):
                report["artifact_sha256"][name] = sha(out / name)
                (out / name).replace(scan / name)
    write_json(scan / "report.json", report)
    return report
