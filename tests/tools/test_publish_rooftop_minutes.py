import json
from pathlib import Path
from threading import Barrier, Event, Thread
from unittest.mock import Mock

import pytest

from tools.publish_rooftop_minutes import analyze, drain


@pytest.mark.parametrize(
    ("overrides", "timeout"),
    [
        ({}, 3600),
        ({"schema": "spf.fixed-burst-profile-verification/v1"}, 900),
        ({"schema": "spf.rooftop-continuous-id-verification/v1"}, 900),
        ({"verified": False}, 900),
        ({"configuration": None}, 900),
        ({"configuration": {"window_ms": 400}}, 900),
        ({"frames": 39}, 900),
        ({"acquired_frames": 40}, 900),
        ({"samples_per_rx": 24_000_000}, 900),
    ],
)
def test_analyzer_wall_timeout_uses_verified_science_profile(
    tmp_path, monkeypatch, overrides, timeout
):
    receipt = dict(
        schema="spf.fixed-direct-async-verification/v1",
        verified=True,
        configuration={"window_ms": 1000},
        frames=40,
        acquired_frames=41,
        samples_per_rx=60_000_000,
        sample_rate_hz=60_000_000,
    )
    (tmp_path / "verified.json").write_text(json.dumps(receipt | overrides))
    process = Mock()
    monkeypatch.setattr("tools.publish_rooftop_minutes.subprocess.run", process)
    analyze(tmp_path, tmp_path / "output")
    assert process.call_args.kwargs == {"check": True, "timeout": timeout}


@pytest.mark.parametrize("raw", [None, b"{", b"[]", b"{}", b"\xff"])
def test_analyzer_default_timeout_for_missing_or_unreadable_receipt(tmp_path, monkeypatch, raw):
    if raw is not None:
        (tmp_path / "verified.json").write_bytes(raw)
    process = Mock()
    monkeypatch.setattr("tools.publish_rooftop_minutes.subprocess.run", process)
    analyze(tmp_path, tmp_path / "output")
    assert process.call_args.kwargs == {"check": True, "timeout": 900}


def test_production_service_runs_ten_recordings_concurrently(tmp_path):
    unit = Path(__file__).resolve().parents[2] / "deploy/systemd/leo-rooftop-minute-publish.service"
    lines = unit.read_text().splitlines()
    (command,) = (line.split() for line in lines if line.startswith("ExecStart="))
    assert command[1:] == ["tools/publish_rooftop_minutes.py", "--replenish", "--limit", "10"]
    assert {
        "Environment=OPENBLAS_NUM_THREADS=1",
        "Environment=OMP_NUM_THREADS=1",
        "Environment=NUMPY_MADVISE_HUGEPAGE=0",
    } <= set(lines)
    limit = int(command[-1])
    names = [f"20261202T16{minute:02d}00Z-01" for minute in range(limit)]
    for name in names:
        (tmp_path / "recordings" / name).mkdir(parents=True)
    gate = Barrier(limit, timeout=5)

    def finish(source, dest):
        gate.wait()
        dest.mkdir()
        (dest / "summary.json").write_text("{}")

    drain(tmp_path, process=finish, limit=limit, replenish=True)
    assert sorted(p.name for p in (tmp_path / "reports").iterdir()) == names


def test_triplet_uses_independent_workers(tmp_path):
    names = [f"20261129T190132Z-0{i}" for i in (1, 2, 3)]
    for name in (*names, "20261129T190132Z-04"):
        (tmp_path / "recordings" / name).mkdir(parents=True)
    gate = Barrier(3, timeout=5)

    def finish(source, dest):
        gate.wait()
        dest.mkdir()
        (dest / "summary.json").write_text("{}")

    assert drain(tmp_path, process=finish) == [(name, "published") for name in names]


def test_retry_backlog_survives_restart_and_bad_capture_does_not_block_next(tmp_path):
    first, second = "20261129T170000Z", "20261129T170100Z"
    for name in (first, second, ".unsealed"):
        (tmp_path / "recordings" / name).mkdir(parents=True)

    def finish(source, dest):
        dest.mkdir()
        (dest / "summary.json").write_text("{}")

    def fail_first(source, dest):
        if source.name == first:
            raise ValueError("integrity failure")
        finish(source, dest)

    assert drain(tmp_path, process=fail_first, clock=lambda: 100) == [
        (first, "analysis_failed"),
        (second, "published"),
    ]
    failure = tmp_path / "work" / f"{first}.json"
    assert json.loads(failure.read_bytes())["attempts"] == 1
    assert not drain(tmp_path, process=finish, clock=lambda: 101)
    assert drain(tmp_path, process=finish, clock=lambda: 131) == [(first, "published")]
    assert not failure.exists()
    assert not drain(tmp_path, process=finish, clock=lambda: 191)


def test_replenish_picks_up_new_window_while_an_older_window_is_running(tmp_path):
    slow, new = "20261202T160000Z-01", "20261202T160100Z-01"
    (tmp_path / "recordings" / slow).mkdir(parents=True)
    entered, published, release = Event(), Event(), Event()
    processed = []

    def process(source, dest):
        if source.name == slow:
            entered.set()
            assert release.wait(5)
        dest.mkdir()
        (dest / "summary.json").write_text("{}")
        processed.append(source.name)
        if source.name == new:
            published.set()

    thread = Thread(
        target=drain,
        args=(tmp_path,),
        kwargs=dict(limit=2, replenish=True, poll_seconds=0.02, process=process),
    )
    thread.start()
    try:
        assert entered.wait(5)
        (tmp_path / "recordings" / new).mkdir()
        assert published.wait(5)
        assert processed == [new]
    finally:
        release.set()
        thread.join(6)
    assert not thread.is_alive()
    assert processed == [new, slow]
