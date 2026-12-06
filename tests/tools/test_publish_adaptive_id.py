import gzip
import hashlib
import json

import pytest

from tools import publish_adaptive_id as pub


def scan(tmp_path):
    run_id = "adaptive-id-20261206T201234Z-0123abcd"
    folder = tmp_path / run_id
    folder.mkdir()
    run = dict(
        schema="leo.adaptive-id-scan/v1",
        run_id=run_id,
        status="complete",
        bank="1-4",
        edge="lower",
        selection_mode="balanced",
        sample_rate_hz=10_000_000,
        rf_bandwidth_hz=8_000_000,
        edge_ms=120,
        id_ms=240,
        gain_db=40,
        targets={str(ch): {} for ch in range(1, 5)},
        pairs=[],
    )
    scored = []
    for i, (ch, edge, state, number) in enumerate(
        [
            (2, "detected", "id_confirmed_active", 0),
            (2, "no_detection", "sync_only", None),
            (2, "no_detection", "id_confirmed_active", 42),
            (1, "detected", "invalid", None),
            (1, "detector_error", "id_confirmed_active", 0),
            (3, "no_detection", "unknown", None),
        ]
    ):
        common = dict(pair_index=i, channel=ch, status="complete")
        leg = dict(
            arm_utc_ns=1796501554000000000 + i * 10**9,
            first_sample_counter=18014398509481984,
            sample_count=2_400_000,
        )
        run["pairs"].append(dict(**common, edge=leg, id=leg))
        starts = [{"epoch": j, "sample_offset": 222 + j * 13_333.3} for j in range(8)]
        if state in {"invalid", "unknown"}:
            starts = []
        scored.append(
            dict(
                **common,
                edge={"status": edge},
                id={
                    "activity_state": state,
                    "number_low15": number,
                    "training_label": 1 if number is not None else None,
                    "status": "conditional_low15" if number is not None else "abstain",
                    "measured_starts": starts,
                    "epochs": 11 if starts else 0,
                    "measured_epochs": len(starts),
                },
                edge_end_to_id_start_ms=43,
            )
        )
    raw = json.dumps(run).encode()
    (folder / "run.json").write_bytes(raw)
    analysis = dict(
        schema="leo.adaptive-id-replay/v1",
        run_id=run_id,
        pairs=scored,
        source_manifest_sha256=hashlib.sha256(raw).hexdigest(),
    )
    return folder, run, analysis


def test_report_distinguishes_unusable_and_valid_nondetections_and_lists_measured_frames(tmp_path):
    _, run, replay = scan(tmp_path)
    report = pub.build_report(run, replay, replay["source_manifest_sha256"])
    assert report["totals"]["decoded_visits"] == 3
    assert report["totals"]["ids"] == [0, 42]
    assert report["totals"]["matched"] == {"decoded": 1, "eligible": 1}
    assert report["totals"]["quiet"] == {"decoded": 1, "eligible": 3}
    assert report["totals"]["excluded_pairs"] == 2
    assert report["totals"]["clock_epochs"] == 44 and report["totals"]["measured_frames"] == 32
    assert report["channels"][0]["matched"]["eligible"] == 0
    assert report["channels"][3]["pairs"] == 0
    assert report["channels"][1]["by_id"] == [
        {"id": 0, "visits": 1, "measured_frames": 8},
        {"id": 42, "visits": 1, "measured_frames": 8},
    ]
    assert report["visits"][1]["frames"][0] == dict(
        epoch=0, sample_counter="18014398509482206", offset_ms=0.0222
    )
    replay["pairs"][1]["edge"]["quality_flags"] = ["adc12_clipping"]
    assert (
        pub.build_report(run, replay, replay["source_manifest_sha256"])["totals"]["quiet"][
            "eligible"
        ]
        == 2
    )


def test_render_and_repeat_from_terminal_scan(tmp_path, monkeypatch):
    folder, _, replay = scan(tmp_path)
    monkeypatch.setattr(pub, "replay", lambda _: replay)
    report = pub.publish(folder)
    monkeypatch.setattr(pub, "replay", lambda _: pytest.fail("sealed replay rerun"))
    assert report == pub.publish(folder)
    for name in report["artifacts"]:
        content = (folder / name).read_bytes()
        assert content.startswith(b"\x89PNG\r\n\x1a\n")
        assert pub.digest(content) == report["artifact_sha256"][name]
    (folder / "timeline.png").write_bytes(b"bad")
    with pytest.raises(ValueError, match="published image changed"):
        pub.publish(folder)


def test_old_replay_without_frames_can_be_backfilled_without_changing_original(
    tmp_path, monkeypatch
):
    folder, _, replay = scan(tmp_path)
    old = json.loads(json.dumps(replay))
    del old["pairs"][0]["id"]["measured_starts"]
    saved = json.dumps(old).encode()
    (folder / "analysis.json").write_bytes(saved)
    monkeypatch.setattr(pub, "replay", lambda _: replay)
    pub.publish(folder)
    assert (folder / "analysis.json").read_bytes() == saved
    assert (folder / "frame-replay.json").is_file()


def test_rejects_unfinished_wrong_manifest_or_unreconciled_frame_counts(tmp_path):
    folder, run, replay = scan(tmp_path)
    with pytest.raises(ValueError, match="replay does not belong"):
        pub.build_report(run, replay, "wrong")
    replay["pairs"][1]["id"]["measured_epochs"] = 999
    with pytest.raises(ValueError, match="frame tally"):
        pub.build_report(run, replay, replay["source_manifest_sha256"])
    run["status"] = "running"
    (folder / "run.json").write_text(json.dumps(run))
    with pytest.raises(ValueError, match="terminal"):
        pub.publish(folder)


def test_empty_failed_capture_publishes_reason_and_zero_eligible_visits(tmp_path):
    folder, run, _ = scan(tmp_path)
    run.update(pairs=[], status="failed", error="station busy", receiver_ids=[0])
    (folder / "run.json").write_text(json.dumps(run))
    report = pub.publish(folder)
    assert report["error"] == "station busy"
    assert report["totals"]["pairs"] == 0 and report["totals"]["matched"]["eligible"] == 0
    assert len(report["channels"]) == 4
    assert report["algorithm"] == "ADAPTID02"
    assert report["adaptid02"]["scored_visits"] == 0
    assert report["adaptid02"]["shared_dwell"]["id_total"] == 0
    assert (folder / "adaptid02-phase.png").read_bytes().startswith(b"\x89PNG")
    ledger = json.loads(gzip.decompress((folder / report["downloads"][0]).read_bytes()))
    assert ledger["visits"] == []


def test_dual_receiver_publication_seals_both_readouts_and_counts_each_dwell_once(
    tmp_path, monkeypatch
):
    from tools.adaptid01_report import unavailable

    folder, run, replay = scan(tmp_path)
    run.update(schema="leo.adaptive-id-scan/v2", receiver_ids=[0, 1], pairs=run["pairs"][:2])
    raw = json.dumps(run).encode()
    (folder / "run.json").write_bytes(raw)
    replay.update(
        algorithm="ADAPTID02",
        schema="leo.adaptive-id-replay/v2",
        source_manifest_sha256=pub.digest(raw),
        pairs=replay["pairs"][:2],
    )
    template = replay["pairs"][0]["id"] | {"adaptid02": unavailable("fixture", "ADAPTID02")}
    for i, row in enumerate(replay["pairs"]):
        lanes = {
            "0": template | {"number_low15": 0},
            "1": template | {"number_low15": 0 if i == 0 else 42},
        }
        row["id"] = {**lanes["0"], "selected_receiver": 0, "receivers": lanes}
        if i:
            row["id"].update(
                number_low15=None,
                training_label=None,
                status="receiver_conflict",
                activity_state="sync_only",
            )
        row["edge"] = {
            "status": "detected",
            "receivers": {"0": {"status": "detected"}, "1": {"status": "no_detection"}},
        }
    monkeypatch.setattr(pub, "replay", lambda _: replay)
    result = pub.publish(folder)
    assert result["schema"] == "leo.adaptive-id-report/v2"
    assert result["different_id_visits"] == 1 and result["totals"]["decoded_visits"] == 2
    assert result["totals"]["ids"] == [0, 42]
    assert result["totals"]["measured_frames"] == 16
    assert result["totals"]["by_id"] == [
        dict(id=0, visits=2, measured_frames=16),
        dict(id=42, visits=1, measured_frames=8),
    ]
    assert result["totals"]["matched"] == {"eligible": 2, "decoded": 2}
    assert result["receiver_totals"]["1"]["quiet"] == {"eligible": 2, "decoded": 2}
    assert result["visits"][1]["id"] is None and result["visits"][1]["ids"] == [0, 42]
    ledger = json.loads(gzip.decompress((folder / "adaptid02-evidence.json.gz").read_bytes()))
    assert ledger["schema"] == "leo.adaptid02-evidence/v2"
    assert ledger["visits"][1]["receivers"]["1"]["native"]["number_low15"] == 42
    compact = json.loads((folder / "analysis.json").read_bytes())
    assert "adaptid02" not in compact["pairs"][1]["id"]["receivers"]["0"]
    for key in ("0", "1"):
        assert result["visits"][0]["receivers"][key]["adaptid02"]["reason"] == "fixture"
    assert pub.publish(folder) == result
    del replay["pairs"][0]["edge"]["receivers"]["1"]
    with pytest.raises(ValueError, match="missing a receiver"):
        pub.build_report(run, replay, replay["source_manifest_sha256"])


def test_adaptid01_evidence_compact_sealing_and_retry(tmp_path, monkeypatch):
    folder, _, replay = scan(tmp_path)
    replay["algorithm"] = "ADAPTID01"
    from tools import adaptid01_report as support

    for pair in replay["pairs"]:
        pair["id"]["adaptid01"] = support.unavailable("no measured clock")
    pair = replay["pairs"][1]
    methods = ("same_frame", "shared_phase")
    counts = {"agree": 7, "total": 11}
    metrics = {m: {key: counts for key in support.METRICS.values()} for m in methods}
    frames = [
        dict(
            slot=i,
            sample_offset=13333 * i,
            measured=i < 8,
            same_frame_deg=[None] * 15,
            shared_phase_deg=[float(i)] * 15,
        )
        for i in range(11)
    ]
    pair["id"]["adaptid01"] = {
        "algorithm": "ADAPTID01",
        "schema": "leo.adaptid01-dwell/v1",
        "status": "scored",
        "coherent_candidate_low15": 0,
        "metrics": metrics,
        "frames": frames,
        "bits": [{"bit": i, **{m: {**counts, "ones": 5} for m in methods}} for i in range(15)],
    }
    monkeypatch.setattr(pub, "replay", lambda _: replay)
    original = support.frame_phase

    def early_exit(*args):
        raise RuntimeError("interrupted render")

    monkeypatch.setattr(support, "frame_phase", early_exit)
    with pytest.raises(RuntimeError, match="interrupted render"):
        pub.publish(folder)
    assert not (folder / "report.json").exists()
    compact = json.loads((folder / "analysis.json").read_bytes())
    assert "adaptid01" not in compact["pairs"][1]["id"]
    assert compact["adaptid01_evidence_sha256"]
    monkeypatch.setattr(pub, "replay", lambda _: pytest.fail("sealed analysis was replayed"))
    monkeypatch.setattr(support, "frame_phase", original)
    report = pub.publish(folder)
    assert report["totals"]["ids"] == [0, 42] and report["visits"][1]["id"] is None
    assert report["adaptid01"]["coherent_candidate_ids_low15"] == [0]
    assert report["visits"][1]["adaptid01"]["coherent_candidate_low15"] == 0
    assert report["visits"][1]["adaptid01"]["bits"][14] == pair["id"]["adaptid01"]["bits"][14]
    assert report["adaptid01"]["shared_dwell"]["marker_agree"] == 7
    assert report["adaptid01"]["shared_dwell"]["id_total"] == 11
    assert (report["adaptid01"]["measured_frames"], report["adaptid01"]["fitted_slots"]) == (8, 11)
    ledger = json.loads(gzip.decompress((folder / "adaptid01-evidence.json.gz").read_bytes()))
    assert ledger["source_manifest_sha256"] == report["source_manifest_sha256"]
    assert ledger["visits"][1]["evidence"]["frames"] == frames
    assert ledger["visits"][1]["first_sample_counter"] == "18014398509481984"
    assert pub.publish(folder) == report
    # A default CLI replay must produce exactly the automatic run's compact receipt.
    from tools import analyze_adaptive_id

    monkeypatch.setattr(analyze_adaptive_id, "replay", lambda _, **_kwargs: replay)
    analyze_adaptive_id.main([str(folder)])
    assert pub.digest((folder / "analysis.json").read_bytes()) == report["analysis_sha256"]
    (folder / "adaptid01-evidence.json.gz").write_bytes(b"corrupted")
    with pytest.raises(ValueError, match="download corrupted"):
        pub.publish(folder)


def test_adaptid02_compacts_gate_details_and_preserves_folds_in_sealed_download(
    tmp_path, monkeypatch
):
    folder, _, replay = scan(tmp_path)
    replay["algorithm"] = "ADAPTID02"
    from tools import adaptid01_report as support

    for pair in replay["pairs"]:
        pair["id"]["adaptid02"] = support.unavailable("no clock", replay["algorithm"])
    identity = replay["pairs"][1]["id"]
    folds = [
        dict(
            fold=i,
            training_slots=12,
            held_slots=4,
            train_word_low15=0,
            training_weight=12.0,
            held_weight=4.0,
            id_projection=[0.1] * 15,
            marker_projection=[0.1] * 4,
        )
        for i in range(4)
    ]
    weights = {
        label: dict(folds=folds, supported_bits=15, supported_markers=4)
        for label in ("equal", "sync")
    }
    identity.update(
        qualified_controls=[],
        frame_holdout=dict(
            scheme="random_frame_4fold",
            seed=20261206,
            fold_by_slot=[0, 1, 2, 3] * 4,
            primary={"weightings": weights},
            controls={str(i): {} for i in range(7)},
        ),
    )
    monkeypatch.setattr(pub, "replay", lambda _: replay)
    result = pub.publish(folder)
    assert not (folder / "adaptid01-evidence.json.gz").exists()
    assert result["downloads"] == ["adaptid02-evidence.json.gz"]
    assert result["artifacts"] == [
        "timeline.png",
        "yield.png",
        "adaptid02-bits.png",
        "adaptid02-phase.png",
    ]
    ledger = json.loads(gzip.decompress((folder / result["downloads"][0]).read_bytes()))
    assert ledger["schema"] == "leo.adaptid02-evidence/v1"
    assert ledger["visits"][1]["native"]["frame_holdout"] == identity["frame_holdout"]
    gate = result["visits"][1]["adaptid02"]["frame_holdout"]
    assert gate["control_count"] == 7
    assert gate["weightings"]["equal"]["folds"][0]["train_word_low15"] == 0
    assert "id_projection" not in gate["weightings"]["equal"]["folds"][0]
    compact = json.loads((folder / "analysis.json").read_bytes())
    assert compact["adaptid02_evidence_sha256"] == result["artifact_sha256"][result["downloads"][0]]
    assert "frame_holdout" not in compact["pairs"][1]["id"]
    assert pub.publish(folder) == result
