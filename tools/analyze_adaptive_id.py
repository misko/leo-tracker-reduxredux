"""Replay each edge and the following ID dwell from an adaptiveID run."""

import argparse
import hashlib
import json
from pathlib import Path

from leo.acquisition.adaptive_id import BLOCK_SAMPLES
from leo.scanner.adaptive_id_detection import detect_edge
from leo.scanner.adaptive_id_evidence import analyze_adaptid01_leg, analyze_adaptid02_leg
from leo.scanner.adaptive_id_evidence import decode_id as decode_id
from leo.scanner.adaptive_id_evidence import load_reader as load_reader
from leo.scanner.adaptive_id_receivers import (
    DUAL_IQ_LAYOUT,
    dwell_quality,
    science_samples,
    score_receivers,
)
from leo.storage.fast_scan import immutable_json


def checked_bytes(root, name, digest):
    filename = (root / name).resolve()
    if not filename.is_relative_to(root):
        raise ValueError("invalid adaptiveID file path")
    payload = filename.read_bytes()
    if hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError(f"hash mismatch: {filename.name}")
    return payload


def verify_dual_buffers(root, leg, gain_db):
    from leo.acquisition.adaptive_id import unpack_dual_metadata

    if (
        leg["receiver_ids"],
        leg["rx_mask"],
        leg["enabled_scan_mask"],
        leg["bytes_per_time_sample"],
        leg["metadata_format"],
    ) != ([0, 1], 3, 15, 8, "SGM1-v6"):
        raise ValueError("unsupported physical receiver layout in dual dwell")
    attestation = leg["attestation"]
    if (
        attestation["rfic_rate_hz"],
        attestation["fpga_rate_hz"],
        attestation["sample_size"],
        attestation["actual_if_hz"],
        attestation["receiver_gains_db"],
    ) != (10_000_000, 10_000_000, 8, leg["actual_if_hz"], [gain_db, gain_db]):
        raise ValueError("dual readback of rates, gain, byte width or tuning differs from scan")
    raw = checked_bytes(root, leg["metadata_file"], leg["metadata_sha256"])
    endpoint = checked_bytes(root, leg["witness_file"], leg["witness_sha256"])
    record_bytes = leg["metadata_record_bytes"]
    count, remainder = divmod(leg["sample_count"], BLOCK_SAMPLES)
    guard = leg["first_sample_counter"] - BLOCK_SAMPLES
    if (
        remainder
        or record_bytes < 8
        or len(raw) != (count + 2) * record_bytes
        or len(endpoint) != BLOCK_SAMPLES * 8
        or leg["guard_samples"] != BLOCK_SAMPLES
        or leg["guard_first_sample_counter"] != guard
        or leg["witness_first_sample_counter"] != leg["end_sample_counter"]
    ):
        raise ValueError("dual guard, science and witness geometry differs from receipt")
    ownership_epoch = None
    for i in range(count + 2):
        record = raw[i * record_bytes : (i + 1) * record_bytes]
        block = unpack_dual_metadata(record, gain_db=gain_db)
        if i == 0:
            ownership_epoch = block.ownership_epoch
        if (
            block.buffer_sequence != i
            or block.stream_id != leg["stream_id"]
            or block.missing_samples_before
            or block.ownership_epoch != ownership_epoch
            or block.samples_per_channel != BLOCK_SAMPLES
            or block.iq_payload_bytes != BLOCK_SAMPLES * 8
            or block.first_sample_sequence != guard + i * BLOCK_SAMPLES
        ):
            raise ValueError("dual native counters or payload geometry disagree with receipt")


def read_leg(root, leg, receiver_ids=(0,), *, gain_db=None):
    length = leg["sample_count"]
    if leg["end_sample_counter"] - leg["first_sample_counter"] != length:
        raise ValueError("science counter interval differs from sample count")
    payload = checked_bytes(root, leg["file"], leg["sha256"])
    samples = science_samples(payload, length, receiver_ids)
    if len(receiver_ids) == 2:
        verify_dual_buffers(root, leg, gain_db)
        if any(
            leg.get(key) != value for key, value in dwell_quality(samples, receiver_ids).items()
        ):
            raise ValueError("dual receiver quality disagrees with saved IQ")
        return samples
    return samples[:, 0, :]


def replay(directory, *, pilot_reader=detect_edge, id_reader=analyze_adaptid02_leg):
    root = directory.resolve()
    manifest = (root / "run.json").read_bytes()
    run = json.loads(manifest)
    receiver_ids = run["receiver_ids"]
    dual = run["schema"] == "leo.adaptive-id-scan/v2"
    if (
        (run["sample_rate_hz"], run["rf_bandwidth_hz"]) != (10_000_000, 8_000_000)
        or (dual and (receiver_ids != [0, 1] or run.get("iq_layout") != DUAL_IQ_LAYOUT))
        or (not dual and (run["schema"] != "leo.adaptive-id-scan/v1" or receiver_ids != [0]))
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
            iq = read_leg(root, leg, receiver_ids, gain_db=run.get("gain_db"))
            flags = leg.get("quality_flags", [])
            score = score_receivers(
                iq if dual else iq[:, None, :],
                receiver_ids,
                leg,
                label,
                pilot_reader if label == "edge" else id_reader,
                channel=channel,
                **({"edge": run["edge"]} if label == "edge" else {}),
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
        schema="leo.adaptive-id-replay/v2" if dual else "leo.adaptive-id-replay/v1",
        **({"receiver_ids": receiver_ids} if dual else {}),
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
