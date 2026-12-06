import hashlib
import json

import pytest

from tools.export_adaptive_id_pairs import dataset


def write_run(root, *, state="id_confirmed_active", label=1, status="conditional_low15"):
    folder = root / "adaptive-id-sample"
    folder.mkdir()
    pair = dict(pair_index=0, channel=2, status="complete", edge_end_to_id_start_samples=500000)
    for role in ("edge", "id"):
        payload = role.encode()
        (folder / role).write_bytes(payload)
        pair[role] = dict(file=role, sha256=hashlib.sha256(payload).hexdigest(), quality_flags=[])
    pair["id_evidence"] = dict(
        activity_state=state, training_label=label, status=status, number_low15=1357
    )
    pair["pilot"] = dict(status="no_detection", detected=False, power_dbfs_ci16=-42, probes=6)
    pair["selection"] = dict(reason="balanced_block", selection_probability=0.25)
    run = dict(
        schema="leo.adaptive-id-scan/v1",
        run_id=folder.name,
        status="complete",
        pairs=[pair],
        policy="balanced-permuted-pairs-v1",
        seed=2,
        edge="lower",
        gain_db=40,
        edge_ms=120,
        id_ms=240,
    )
    (folder / "run.json").write_text(json.dumps(run))
    return folder, run, pair


@pytest.mark.parametrize(
    "state,label,status,decoded,eligible",
    [
        ("id_confirmed_active", 1, "conditional_low15", 1, True),
        ("sync_only", None, "abstain", 0, True),
        ("unknown", None, "abstain", 0, True),
        ("invalid", None, "invalid", None, False),
        ("error", None, "error", None, False),
    ],
)
def test_capture_pair_labels_are_distinct_from_edge_features(
    tmp_path, state, label, status, decoded, eligible
):
    write_run(tmp_path, state=state, label=label, status=status)
    result = dataset(tmp_path)
    (row,) = result["rows"]
    assert row["id_dwell_activity_positive"] == label and row["next_id_decoded"] == decoded
    assert row["eligible_for_decode_prediction"] is eligible
    assert row["edge_features"]["power_dbfs_ci16"] == -42
    assert not any("id" in key for key in row["edge_features"])
    assert row["audit"]["selection"]["selection_probability"] == 0.25
    assert row["audit"]["evidence_source"] == "capture"
    assert result["activity_counts"] == {state: 1}


def test_open_clipped_and_partial_pairs(tmp_path):
    folder, run, pair = write_run(tmp_path)
    pair["edge"]["quality_flags"] = ["adc12_clipping"]
    run["pairs"].append(dict(pair, pair_index=1, status="incomplete"))
    (folder / "run.json").write_text(json.dumps(run))
    clipped, partial = dataset(tmp_path)["rows"]
    assert clipped["id_dwell_activity_positive"] == 1
    assert clipped["eligible_for_decode_prediction"] is False
    assert partial["id_dwell_activity_positive"] is None and partial["next_id_decoded"] is None
    run["status"] = "running"
    (folder / "run.json").write_text(json.dumps(run))
    assert dataset(tmp_path)["excluded_open_runs"] == [folder.name]


def test_prefers_replay_tied_to_same_manifest_and_pair(tmp_path):
    folder, run, pair = write_run(tmp_path)
    source = hashlib.sha256((folder / "run.json").read_bytes()).hexdigest()
    row = dict(
        pair_index=0,
        channel=2,
        status="complete",
        edge=pair["pilot"],
        id=dict(activity_state="sync_only", status="abstain", training_label=None),
    )
    replay = dict(
        schema="leo.adaptive-id-replay/v1",
        algorithm="ADAPTID02",
        run_id=folder.name,
        source_manifest_sha256=source,
        pairs=[row],
    )
    (folder / "analysis.json").write_text(json.dumps(replay))
    (result,) = dataset(tmp_path)["rows"]
    assert result["next_id_decoded"] == 0 and result["audit"]["evidence_source"] == "replay"
    assert result["audit"]["id_algorithm"] == "ADAPTID02"
    row["channel"] = 3
    (folder / "analysis.json").write_text(json.dumps(replay))
    with pytest.raises(ValueError, match="identity changed"):
        dataset(tmp_path)
    run["gain_db"] = 32
    (folder / "run.json").write_text(json.dumps(run))
    with pytest.raises(ValueError, match="stale replay"):
        dataset(tmp_path)


def test_no_physical_negative_can_enter_dataset(tmp_path):
    write_run(tmp_path, state="unknown", label=0, status="abstain")
    with pytest.raises(ValueError, match="physical activity label"):
        dataset(tmp_path)


def test_dual_export_uses_selected_edge_quality_and_preserves_lane_identity(tmp_path):
    folder, run, pair = write_run(tmp_path)
    run.update(schema="leo.adaptive-id-scan/v2", receiver_ids=[0, 1])
    pair["edge"]["quality_flags"] = ["adc12_clipping"]
    pair["pilot"].update(selected_receiver=1, quality_flags=[])
    pair["id_evidence"].update(
        selected_receiver=0,
        confirmed_ids_low15=[1357],
        receivers={"0": {"number_low15": 1357}, "1": {"number_low15": None}},
    )
    (folder / "run.json").write_text(json.dumps(run))
    (row,) = dataset(tmp_path)["rows"]
    assert row["eligible_for_decode_prediction"] and row["next_id_decoded"] == 1
    assert row["audit"]["selected_edge_receiver"] == 1
    assert row["audit"]["id_by_receiver"] == {"0": 1357, "1": None}
