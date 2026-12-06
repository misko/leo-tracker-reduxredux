import json

import pytest

from tools import run_adaptid04_cycle as worker
from tools.adaptid04_edges import timing_stats
from tools.publish_adaptid04 import publish


def stub_record(pending, scan_id, *, seconds):
    assert seconds == 300
    scan = pending / scan_id
    scan.mkdir()
    (scan / "run.json").write_text(
        json.dumps(
            dict(
                run_id=scan_id,
                kind="continuous_short_window_run",
                state="failed",
                fault="station lock busy",
            )
        )
    )
    chunk = scan / "sealed-segment" / "part.iq"
    chunk.parent.mkdir()
    chunk.write_bytes(b"example")
    return scan


def test_failure_archives_nested_iq_and_exposes_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "RESERVE", 0)
    dest = tmp_path / "bulk"
    spool = tmp_path / "nvme"
    state = tmp_path / "state"
    worker.cycle(spool, dest, state, record=stub_record, check_volumes=lambda: None)
    (scan,) = dest.iterdir()
    report = json.loads((scan / "report.json").read_text())
    assert report["algorithm"] == "ADAPTID04" and report["error"] == "station lock busy"
    assert report["native"] is None and (scan / "sealed-segment/part.iq").read_bytes() == b"example"
    assert not list((spool / "pending").iterdir()) and not (state / "radio-review").exists()


def test_archive_retries_verify_every_member_and_reject_symlinks(tmp_path):
    pending, dest = tmp_path / "pending", tmp_path / "bulk"
    pending.mkdir()
    dest.mkdir()
    scan = stub_record(pending, "adaptive-id-20261206T120000Z-a1234567", seconds=300)
    publish(scan)
    worker.archive_tree(scan, dest)
    worker.archive_tree(scan, dest)
    (dest / scan.name / "sealed-segment/part.iq").write_bytes(b"changed")
    with pytest.raises(FileExistsError):
        worker.archive_tree(scan, dest)
    (scan / "link").symlink_to(tmp_path)
    with pytest.raises(ValueError):
        worker.archive_tree(scan, dest)


def test_retry_rejects_a_report_with_only_part_of_its_inventory(tmp_path):
    scan = stub_record(tmp_path, "adaptive-id-20261206T120000Z-a1234567", seconds=300)
    report = publish(scan)
    report.update(status="complete", native={})
    (scan / "report.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="terminal status"):
        publish(scan)


def test_pending_interrupted_capture_archived_then_blocks_next_arm(tmp_path):
    spool, dest, state = tmp_path / "spool", tmp_path / "bulk", tmp_path / "state"
    pending = spool / "pending"
    pending.mkdir(parents=True)
    scan = stub_record(pending, "adaptive-id-20261206T120000Z-a1234567", seconds=300)
    path = scan / "run.json"
    m = json.loads(path.read_text())
    m.update(state="running", fault=None)
    path.write_text(json.dumps(m))
    with pytest.raises(RuntimeError, match="restoration"):
        worker.cycle(
            spool, dest, state, record=lambda *_: pytest.fail("armed"), check_volumes=lambda: None
        )
    assert (dest / scan.name / "interrupted-run.json").is_file()
    assert (state / "radio-review" / (scan.name + ".json")).is_file()


def test_native_timing_counter_cadence_and_trailing_edge():
    visits = [
        dict(
            visit=i,
            start=i * 440000,
            end=i * 440000 + 200000,
            profile_crc32=i % 8,
            actual_if_hz=100 + i % 8,
            clipped=int(i == 8),
            out_of_range=0,
        )
        for i in range(17)
    ]
    manifest = dict(
        durable_windows=17, device_terminal=dict(delivered=17, iq_bytes=17 * 200000 * 8)
    )
    stats = timing_stats(visits, manifest)
    assert stats["slots_per_role"] == {"edge": 9, "id": 8}
    assert stats["same_target_revisit_ms"]["id"]["median"] == 352
    assert stats["all_adjacent_end_to_start_gap_ms"]["median"] == 24
    assert stats["per_target"][0]["clipped_physical"] == 1
    visits[3]["visit"] = 2
    with pytest.raises(ValueError, match="ledger"):
        timing_stats(visits, manifest)
