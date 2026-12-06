"""Export observed edge features and subsequent ID outcomes from terminal paired scans."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from leo.storage.fast_scan import immutable_json


def iq_reference(folder, leg):
    if not leg:
        return None
    path = (folder / leg["file"]).resolve()
    if not path.is_relative_to(folder) or not path.is_file():
        raise ValueError(f"invalid science file in {folder.name}")
    return {"path": str(path), "sha256": leg["sha256"]}


def read_scan(folder):
    folder = folder.resolve()
    manifest = (folder / "run.json").read_bytes()
    run = json.loads(manifest)
    replay_schema = {
        "leo.adaptive-id-scan/v1": "leo.adaptive-id-replay/v1",
        "leo.adaptive-id-scan/v2": "leo.adaptive-id-replay/v2",
    }.get(run["schema"])
    if replay_schema is None or run["run_id"] != folder.name:
        raise ValueError(f"unexpected recording identity in {folder}")
    if run["status"] not in {"complete", "failed", "stopped", "time_limit"}:
        return None
    digest = hashlib.sha256(manifest).hexdigest()
    algorithm = run.get("capture_id_algorithm")
    replay_file = folder / "analysis.json"
    replayed = None
    if replay_file.exists():
        replay = json.loads(replay_file.read_bytes())
        if (
            replay["schema"] != replay_schema
            or replay["source_manifest_sha256"] != digest
            or replay["run_id"] != run["run_id"]
        ):
            raise ValueError(f"stale replay for {folder.name}")
        replayed = replay["pairs"]
        algorithm = replay.get("algorithm")
        if len(replayed) != len(run["pairs"]):
            raise ValueError(f"replay pair count differs for {folder.name}")
    rows = []
    for index, pair in enumerate(run["pairs"]):
        observed = replayed[index] if replayed is not None else pair
        if (
            any(observed[key] != pair[key] for key in ("pair_index", "channel", "status"))
            or index != pair["pair_index"]
        ):
            raise ValueError(f"pair identity changed in {folder.name}")
        edge_iq, id_iq = pair.get("edge"), pair.get("id")
        if replayed is None:
            pilot = pair.get("pilot") or {}
            identity = pair.get("id_evidence") or {}
        else:
            pilot = observed.get("edge") or {}
            identity = observed.get("id") or {}
        state = identity.get("activity_state", "unavailable")
        id_dwell_label = identity.get("training_label")
        complete = pair["status"] == "complete" and edge_iq is not None and id_iq is not None
        if (
            id_dwell_label is not None and (type(id_dwell_label) is not int or id_dwell_label != 1)
        ) or ((id_dwell_label == 1) != (state == "id_confirmed_active")):
            raise ValueError(f"invalid physical activity label in {folder.name} pair {index}")
        label = id_dwell_label if complete else None
        # A completed blind decoder can adjudicate its own success. A miss cannot
        # adjudicate physical signal absence. Missing measurements have neither target.
        decoded = None
        if complete and label == 1:
            decoded = 1
        elif complete and identity.get("status") == "abstain" and state in {"sync_only", "unknown"}:
            decoded = 0
        dual = run["schema"] == "leo.adaptive-id-scan/v2"
        edge_flags = (pilot if dual else edge_iq or {}).get("quality_flags", [])
        id_flags = (identity if dual else id_iq or {}).get("quality_flags", [])
        usable_edge = (
            complete and not edge_flags and pilot.get("status") in {"detected", "no_detection"}
        )
        rows.append(
            {
                "run_id": run["run_id"],
                "pair_index": index,
                "pair_status": pair["status"],
                "policy": run["policy"],
                "activity_state": state,
                "id_dwell_activity_positive": label,
                "next_id_decoded": decoded,
                "eligible_for_decode_prediction": usable_edge and decoded is not None,
                "edge_features": {
                    "channel": pair["channel"],
                    "edge": run["edge"],
                    "gain_db": run["gain_db"],
                    "dwell_ms": run["edge_ms"],
                    "actual_if_hz": (edge_iq or {}).get("actual_if_hz"),
                    "detector_status": pilot.get("status"),
                    "detected": pilot.get("detected"),
                    "power_dbfs_ci16": pilot.get("power_dbfs_ci16"),
                    "probes": pilot.get("probes"),
                    "hits": pilot.get("hits", []),
                },
                "audit": {
                    **({"id_algorithm": algorithm} if algorithm else {}),
                    "selection": pair.get("selection"),
                    "seed": run.get("seed"),
                    "quality_flags_edge": edge_flags,
                    "quality_flags_id": id_flags,
                    **(
                        {
                            "receiver_ids": run["receiver_ids"],
                            "selected_edge_receiver": pilot.get("selected_receiver"),
                            "selected_id_receiver": identity.get("selected_receiver"),
                            "confirmed_ids_low15": identity.get("confirmed_ids_low15", []),
                            "id_by_receiver": {
                                lane: result.get("number_low15")
                                for lane, result in identity.get("receivers", {}).items()
                            },
                        }
                        if dual
                        else {}
                    ),
                    "id_dwell_ms": run["id_ms"],
                    "edge_iq": iq_reference(folder, edge_iq),
                    "id_iq": iq_reference(folder, id_iq),
                    "edge_to_id_gap_samples": pair.get("edge_end_to_id_start_samples"),
                    "edge_arm_utc_ns": (edge_iq or {}).get("arm_utc_ns"),
                    "id_arm_utc_ns": (id_iq or {}).get("arm_utc_ns"),
                    "id_status": identity.get("status"),
                    "number_low15": identity.get("number_low15"),
                    "id_measured_epochs": identity.get("measured_epochs"),
                    "edge_receiver_sha256": pilot.get("receiver_sha256"),
                    "id_reader_sha256": identity.get("reader_sources_sha256"),
                    "source_manifest_sha256": digest,
                    "evidence_source": "replay" if replayed is not None else "capture",
                },
            }
        )
    return rows


def dataset(root):
    if not root.is_dir():
        raise ValueError(f"paired scan root does not exist: {root}")
    rows = []
    open_runs = []
    for path in sorted(root.glob("adaptive-id-*/run.json")):
        visit_rows = read_scan(path.parent)
        if visit_rows is None:
            open_runs.append(path.parent.name)
        else:
            rows.extend(visit_rows)
    return dict(
        schema="leo.adaptive-id-training-pairs/v1",
        rows=rows,
        excluded_open_runs=open_runs,
        activity_counts=dict(Counter(r["activity_state"] for r in rows)),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path("/srv/bulk/leo/rooftop-minute/adaptive-id")
    )
    parser.add_argument("--output", type=Path, required=True, help="new immutable JSON snapshot")
    args = parser.parse_args()
    data = dataset(args.root)
    immutable_json(args.output, data)
    print(
        json.dumps(
            dict(
                path=str(args.output),
                pairs=len(data["rows"]),
                activity_counts=data["activity_counts"],
            )
        )
    )


if __name__ == "__main__":
    main()
