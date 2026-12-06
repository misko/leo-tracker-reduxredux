"""Replay each edge and the following ID dwell from an adaptiveID run."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from leo.acquisition.adaptive_id import BLOCK_SAMPLES
from leo.scanner.adaptive_id_detection import detect_edge
from leo.scanner.adaptive_id_evidence import analyze_adaptid01_leg, analyze_adaptid02_leg
from leo.scanner.adaptive_id_evidence import decode_id as decode_id
from leo.scanner.adaptive_id_evidence import load_reader as load_reader
from leo.storage.fast_scan import immutable_json


def read_leg(root, leg):
    filename = (root / leg["file"]).resolve()
    if not filename.is_relative_to(root) or leg["sample_count"] <= 0:
        raise ValueError("invalid adaptiveID science file")
    length = leg["sample_count"]
    if leg["end_sample_counter"] - leg["first_sample_counter"] != length:
        raise ValueError("science counter interval differs from sample count")
    payload = filename.read_bytes()
    if len(payload) != 4 * length or hashlib.sha256(payload).hexdigest() != leg["sha256"]:
        raise ValueError(f"science length or hash mismatch: {filename.name}")
    return np.frombuffer(payload, "<i2").reshape(-1, 2)


def replay(directory, *, pilot_reader=detect_edge, id_reader=analyze_adaptid02_leg):
    root = directory.resolve()
    manifest = (root / "run.json").read_bytes()
    run = json.loads(manifest)
    if (run["schema"], run["sample_rate_hz"], run["rf_bandwidth_hz"], run["receiver_ids"]) != (
        "leo.adaptive-id-scan/v1",
        10_000_000,
        8_000_000,
        [0],
    ):
        raise ValueError("unsupported adaptiveID scan geometry")
    if run["status"] not in {"complete", "failed", "stopped", "time_limit"}:
        raise ValueError("wait for the capture to publish its terminal manifest")
    rows = []
    paths = set()
    for index, pair in enumerate(run["pairs"]):
        if pair["pair_index"] != index:
            raise ValueError("pair indices must follow capture order")
        channel = pair["channel"]
        row = dict(
            pair_index=index, channel=channel, status=pair["status"], association="unresolved"
        )
        for label in ("edge", "id"):
            leg = pair.get(label)
            if leg is None:
                if pair["status"] == "complete":
                    raise ValueError("complete pair is missing an RF dwell")
                row[label] = (
                    {
                        "status": "unavailable",
                        "activity_state": "unavailable",
                        "training_label": None,
                    }
                    if label == "id"
                    else {"status": "unavailable", "detected": False}
                )
                continue
            filename = (root / leg["file"]).resolve()
            if filename in paths:
                raise ValueError("one science file is assigned to multiple dwells")
            paths.add(filename)
            iq = read_leg(root, leg)
            flags = leg.get("quality_flags", [])
            if label == "edge":
                try:
                    score = pilot_reader(
                        iq, channel=channel, edge=run["edge"], actual_if_hz=leg["actual_if_hz"]
                    )
                except Exception as exc:
                    score = {
                        "status": "detector_error",
                        "detected": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }
            else:
                score = id_reader(
                    iq, channel=channel, actual_if_hz=leg["actual_if_hz"], quality_flags=flags
                )
            row[label] = {
                "sha256": leg["sha256"],
                "actual_if_hz": leg["actual_if_hz"],
                "stream_id": leg["stream_id"],
                "quality_flags": flags,
                "first_sample_counter": leg["first_sample_counter"],
                "end_sample_counter": leg["end_sample_counter"],
                **score,
            }
        row["activity_state"] = row["id"]["activity_state"]
        row["training_label"] = (
            row["id"]["training_label"] if pair["status"] == "complete" else None
        )
        if pair["status"] != "complete":
            rows.append(row)
            continue
        gap = row["id"]["first_sample_counter"] - row["edge"]["end_sample_counter"]
        if (
            gap < 2 * BLOCK_SAMPLES
            or gap != pair["edge_end_to_id_start_samples"]
            or row["edge"]["stream_id"] == row["id"]["stream_id"]
        ):
            raise ValueError("sequential RF windows disagree with the recorded pair timing")
        row["edge_end_to_id_start_ms"] = gap / 10_000
        rows.append(row)
    complete = [r for r in rows if r["status"] == "complete"]
    result = dict(
        schema="leo.adaptive-id-replay/v1",
        run_id=run["run_id"],
        source_manifest_sha256=hashlib.sha256(manifest).hexdigest(),
        pairs=rows,
        complete_pairs=len(complete),
        incomplete_pairs=len(rows) - len(complete),
        matched_edge_visits=sum(
            r["edge"]["detected"] and not r["edge"]["quality_flags"] for r in complete
        ),
        conditional_id_visits=sum(r["activity_state"] == "id_confirmed_active" for r in complete),
        association_basis="Successive RF dwells on one channel. Spacecraft linkage is unresolved.",
    )
    if id_reader is analyze_adaptid02_leg:
        result["algorithm"] = "ADAPTID02"
    elif id_reader is analyze_adaptid01_leg:
        result["algorithm"] = "ADAPTID01"
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--algorithm",
        choices=("ADAPTID01", "ADAPTID02"),
        help="Defaults to ADAPTID02 for a new replay. A sealed replay keeps its version.",
    )
    args = parser.parse_args(argv)
    canonical = args.run_directory / "analysis.json"
    path = args.output or canonical
    sealing = path.resolve() == canonical.resolve()
    algorithm = args.algorithm
    if sealing and canonical.exists():
        previous = json.loads(canonical.read_bytes())
        previous_version = previous.get("algorithm")
        if previous_version not in ("ADAPTID01", "ADAPTID02") or (
            f"{previous_version.lower()}_evidence_sha256" not in previous
        ):
            parser.error("this run has a sealed earlier replay; use --output with a fresh path")
        if algorithm is not None and algorithm != previous_version:
            parser.error(
                "this replay is sealed with another algorithm; use --output with a fresh path"
            )
        algorithm = previous_version
    if algorithm == "ADAPTID01":
        result = replay(args.run_directory, id_reader=analyze_adaptid01_leg)
    else:
        result = replay(args.run_directory)
    if sealing:
        from tools.adaptid01_report import prepare_evidence

        run = json.loads((args.run_directory / "run.json").read_bytes())
        _, result = prepare_evidence(args.run_directory, result, run)
    immutable_json(path, result)
    print(json.dumps({k: v for k, v in result.items() if k != "pairs"}))


if __name__ == "__main__":
    main()
