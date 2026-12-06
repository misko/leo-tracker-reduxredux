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
