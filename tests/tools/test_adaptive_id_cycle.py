import fcntl
import json
from unittest.mock import Mock

import pytest

from tools import run_adaptive_id_cycle as worker

ID = "adaptive-id-20261206T120000Z-1234abcd"


def write_run(pending):
    scan = pending / ID
    scan.mkdir(parents=True)
    (scan / "run.json").write_text(
        json.dumps(
            {
                "schema": "leo.adaptive-id-scan/v1",
                "run_id": ID,
                "status": "complete",
                "pairs": [],
                "restoration": {"verified": True},
            }
        )
    )
    (scan / "pair-00000-edge.ci16").write_bytes(b"science")
    return scan


def publish(scan):
    for filename in ("report.json", "timeline.png", "yield.png"):
        (scan / filename).write_text("public")


def run(base, **options):
    args = dict(record_scan=write_run, publish=publish, check_mount=lambda _: True)
    worker.cycle(base / "state", base / "bulk", **(args | options))


def test_balanced_record_arguments(monkeypatch, tmp_path):
    from tools import record_adaptive_id

    main = Mock()
    monkeypatch.setattr(record_adaptive_id, "main", main)
    worker.record(tmp_path)
    argv = main.call_args.args[0]
    assert dict(zip(argv[1::2], argv[2::2], strict=True)) == {
        "--root": str(tmp_path),
        "--host": "192.168.1.20",
        "--bank": "1-4",
        "--receivers": "both",
        "--edge": "lower",
        "--selection": "balanced",
        "--pairs": "16",
        "--seconds": "120",
        "--edge-ms": "120",
        "--id-ms": "240",
        "--gain-db": "32",
    }


def test_cycle_archives_files_then_frees_spool(tmp_path):
    run(tmp_path)
    archive = tmp_path / "bulk/leo/rooftop-minute/adaptive-id" / ID
    assert (archive / "pair-00000-edge.ci16").read_bytes() == b"science"
    assert set(p.name for p in archive.iterdir()) == {
        "report.json",
        "run.json",
        "timeline.png",
        "yield.png",
        "pair-00000-edge.ci16",
    }
    assert not list((tmp_path / "state/pending").iterdir())
    assert not list((tmp_path / "state/archived").iterdir())


@pytest.mark.parametrize("algorithm", ["ADAPTID01", "ADAPTID02"])
def test_journal_identifies_algorithm_and_separates_scored_and_decoded_visits(
    tmp_path, capsys, algorithm
):
    def publish_scored(scan):
        publish(scan)
        return {
            "algorithm": algorithm,
            algorithm.lower(): {"scored_visits": 3},
            "totals": {"measured_frames": 23, "decoded_visits": 0},
        }

    run(tmp_path, publish=publish_scored)
    event = json.loads(capsys.readouterr().out)
    assert event["archived_run"] == ID
    assert event["algorithm"] == algorithm and event["scored_visits"] == 3
    assert event["measured_frames"] == 23 and event["decoded_visits"] == 0
    assert event["publish_seconds"] >= 0


def test_publish_failure_retains_iq_and_retries_before_capture(tmp_path):
    with pytest.raises(OSError, match="unavailable"):
        run(tmp_path, publish=Mock(side_effect=OSError("unavailable")))
    pending = tmp_path / "state/pending" / ID
    assert (pending / "pair-00000-edge.ci16").read_bytes() == b"science"
    destination = tmp_path / "bulk/leo/rooftop-minute/adaptive-id"
    assert not (destination / ID).exists()
    # A previous interrupted archive may have a truncated destination payload.
    partial = destination / (".incoming-" + ID)
    partial.mkdir()
    (partial / "pair-00000-edge.ci16").write_bytes(b"broken")

    def next_scan(_pending):
        assert (destination / ID / "pair-00000-edge.ci16").read_bytes() == b"science"
        assert not pending.exists()

    run(tmp_path, record_scan=next_scan)


def test_closed_archive_with_name_collision_never_discards_local_iq(tmp_path):
    run(tmp_path)
    archive = tmp_path / "bulk/leo/rooftop-minute/adaptive-id" / ID
    (archive / "pair-00000-edge.ci16").write_bytes(b"unrelated")
    with pytest.raises(FileExistsError, match="differs"):
        run(tmp_path)
    assert (tmp_path / "state/pending" / ID / "pair-00000-edge.ci16").read_bytes() == b"science"
    assert (archive / "pair-00000-edge.ci16").read_bytes() == b"unrelated"


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_locally_interrupted_run_preserves_original_manifest(tmp_path, version):
    scan = write_run(tmp_path / "state/pending")
    manifest = scan / "run.json"
    data = json.loads(manifest.read_bytes())
    data.update(
        schema=f"leo.adaptive-id-scan/{version}", status="running", pairs=[{"status": "capturing"}]
    )
    manifest.write_text(json.dumps(data))
    run(tmp_path, record_scan=Mock(side_effect=AssertionError), drain_only=True)
    archive = tmp_path / "bulk/leo/rooftop-minute/adaptive-id" / ID
    assert json.loads((archive / "interrupted-run.json").read_bytes()) == data
    report = json.loads((archive / "run.json").read_bytes())
    assert report["status"] == "failed" and report["pairs"][0]["status"] == "incomplete"
    with pytest.raises(RuntimeError, match="restoration was not verified"):
        run(tmp_path, record_scan=Mock(side_effect=AssertionError))


def test_no_capture_without_safe_destination_or_lock(tmp_path, monkeypatch):
    refuse = Mock(side_effect=AssertionError)
    with pytest.raises(OSError, match="mounted"):
        run(tmp_path, record_scan=refuse, check_mount=lambda _: False)
    monkeypatch.setattr(worker.shutil, "disk_usage", lambda _: Mock(free=worker.HEADROOM - 1))
    with pytest.raises(OSError, match="1 GiB"):
        run(tmp_path, record_scan=refuse)
    with (tmp_path / "state/cycle.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BlockingIOError):
            run(tmp_path, record_scan=refuse)
    refuse.assert_not_called()
