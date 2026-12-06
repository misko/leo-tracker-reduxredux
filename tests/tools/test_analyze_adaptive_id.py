import hashlib
import json

import numpy as np
import pytest

from tools import analyze_adaptive_id as analysis


def write_pair(directory):
    data = np.arange(100, dtype="<i2").tobytes()
    common = dict(
        sha256=hashlib.sha256(data).hexdigest(),
        first_sample_counter=400,
        end_sample_counter=450,
        stream_id=3,
        sample_count=50,
    )
    pair = {
        "pair_index": 0,
        "channel": 2,
        "status": "complete",
        "edge_end_to_id_start_samples": 450000,
    }
    for role, center in [("edge", 1209687500), ("id", 1308476562)]:
        name = role + ".ci16"
        (directory / name).write_bytes(data)
        pair[role] = common | {"file": name, "actual_if_hz": center}
    pair["id"].update(first_sample_counter=450450, end_sample_counter=450500, stream_id=4)
    run = dict(
        schema="leo.adaptive-id-scan/v1",
        run_id="test",
        edge="lower",
        status="failed",
        receiver_ids=[0],
        sample_rate_hz=10_000_000,
        rf_bandwidth_hz=8_000_000,
        pairs=[pair, {"pair_index": 1, "channel": 4, "status": "incomplete"}],
    )
    (directory / "run.json").write_text(json.dumps(run))
    return run


def test_complete_and_interrupted_pair_have_separate_evidence(tmp_path):
    write_pair(tmp_path)
    row = analysis.replay(
        tmp_path,
        pilot_reader=lambda *_args, **_kwargs: {"detected": False},
        id_reader=lambda _iq, **_kwargs: {
            "status": "conditional_low15",
            "number_low15": 0,
            "id_mask": 32767,
            "activity_state": "id_confirmed_active",
            "training_label": 1,
        },
    )
    assert row["matched_edge_visits"] == 0 and row["conditional_id_visits"] == 1
    assert row["complete_pairs"] == row["incomplete_pairs"] == 1
    assert row["pairs"][0]["association"] == "unresolved"
    assert row["pairs"][0]["id"]["number_low15"] == 0
    assert row["pairs"][0]["training_label"] == 1
    assert row["pairs"][1]["id"]["activity_state"] == "unavailable"
    assert row["pairs"][1]["training_label"] is None


@pytest.mark.parametrize("bad", ["file", "sha256", "sample_count"])
def test_replay_rejects_duplicate_path_and_invalid_id_binding(tmp_path, bad):
    run = write_pair(tmp_path)
    changes = {"file": "edge.ci16", "sha256": "0" * 64, "sample_count": 40, "actual_if_hz": 0}
    run["pairs"][0]["id"][bad] = changes[bad]
    (tmp_path / "run.json").write_text(json.dumps(run))
    with pytest.raises(ValueError):
        analysis.replay(
            tmp_path,
            pilot_reader=lambda *_args, **_kwargs: {"detected": False},
            id_reader=lambda _iq, **_kwargs: pytest.fail("invalid IQ reached decoder"),
        )


def test_replay_preserves_pilot_failure_and_invalid_id_quality(tmp_path):
    run = write_pair(tmp_path)
    run["pairs"][0]["id"]["quality_flags"] = ["adc12_clipping"]
    (tmp_path / "run.json").write_text(json.dumps(run))

    def broken(*_args, **_kwargs):
        raise RuntimeError("receiver unavailable")

    result = analysis.replay(tmp_path, pilot_reader=broken)
    pair = result["pairs"][0]
    assert pair["edge"]["status"] == "detector_error"
    assert pair["id"]["quality_flags"] == ["adc12_clipping"]
    assert pair["activity_state"] == "invalid" and pair["training_label"] is None
    assert result["matched_edge_visits"] == 0 and result["conditional_id_visits"] == 0


def test_even_an_internally_consistent_gap_must_cover_guard_and_witness(tmp_path):
    run = write_pair(tmp_path)
    pair = run["pairs"][0]
    pair["edge_end_to_id_start_samples"] = 150
    pair["id"].update(first_sample_counter=600, end_sample_counter=650)
    (tmp_path / "run.json").write_text(json.dumps(run))
    with pytest.raises(ValueError, match="pair timing"):
        analysis.replay(tmp_path, pilot_reader=lambda *_a, **_kw: {"detected": False})


def test_open_manifest_cannot_seal_partial_replay(tmp_path):
    run = write_pair(tmp_path)
    run["status"] = "starting"
    (tmp_path / "run.json").write_text(json.dumps(run))
    with pytest.raises(ValueError, match="terminal manifest"):
        analysis.replay(tmp_path)


def test_default_replay_labels_new_algorithm_and_retains_old_reader(tmp_path):
    write_pair(tmp_path)
    default = analysis.replay(tmp_path, pilot_reader=lambda *a, **k: {"detected": False})
    legacy = analysis.replay(
        tmp_path,
        pilot_reader=lambda *a, **k: {"detected": False},
        id_reader=analysis.analyze_adaptid01_leg,
    )
    assert default["algorithm"] == "ADAPTID02" and "adaptid02" in default["pairs"][0]["id"]
    assert legacy["algorithm"] == "ADAPTID01" and "adaptid01" in legacy["pairs"][0]["id"]


def test_switching_version_requires_a_separate_output_for_a_sealed_result(tmp_path, monkeypatch):
    canonical = tmp_path / "analysis.json"
    canonical.write_text(json.dumps({"algorithm": "ADAPTID01", "adaptid01_evidence_sha256": "abc"}))
    monkeypatch.setattr(
        analysis, "replay", lambda *_a, **_k: pytest.fail("sealed analysis was reopened")
    )
    with pytest.raises(SystemExit, match="2"):
        analysis.main([str(tmp_path), "--algorithm", "ADAPTID02"])
    assert list(tmp_path.iterdir()) == [canonical]


def test_legacy_replay_requires_a_fresh_output_before_writing_sidecars(tmp_path, monkeypatch):
    old = tmp_path / "analysis.json"
    original = b'{"schema":"leo.adaptive-id-replay/v1"}'
    old.write_bytes(original)
    with monkeypatch.context() as patch:
        patch.setattr(analysis, "replay", lambda *_: pytest.fail("legacy archive was reopened"))
        with pytest.raises(SystemExit, match="2"):
            analysis.main([str(tmp_path)])
    assert list(tmp_path.iterdir()) == [old]
    assert old.read_bytes() == original
    monkeypatch.setattr(analysis, "replay", lambda _: {"algorithm": "ADAPTID01", "pairs": []})
    output = tmp_path / "new-replay.json"
    analysis.main([str(tmp_path), "--output", str(output)])
    assert json.loads(output.read_bytes())["algorithm"] == "ADAPTID01"
    assert old.read_bytes() == original
