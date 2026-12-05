import json
from datetime import UTC, datetime

import pytest

from tools import publish_rooftop_minutes as publisher
from tools import record_rooftop_minute as recorder

NOW_NS = int(datetime(2026, 12, 5, tzinfo=UTC).timestamp()) * recorder.SECOND


def archive(root, age, status=None, index=1):
    name = f"{recorder.slot_id(NOW_NS - age * recorder.SECOND)}-{index:02}"
    (root / "recordings" / name).mkdir(parents=True)
    if status:
        work = root / "work"
        work.mkdir(exist_ok=True)
        recorder.write_json(work / f"{name}.json", {"status": status})
    return name


def test_running_worker_gets_own_total_age_deadline(tmp_path):
    live = archive(tmp_path, 700, "analyzing")
    waiting = archive(tmp_path, 290)
    with publisher.analysis_lease(tmp_path / "recordings" / live):
        state = recorder.analysis_pacing(tmp_path, NOW_NS, 6, 300, 1200, start_period_s=45)
        assert state == json.loads((tmp_path / "pacing.json").read_bytes())
        assert recorder.analysis_pacing(tmp_path, NOW_NS, 4, 300, 1200)["reasons"] == [
            "insufficient_analysis_capacity"
        ]
        assert recorder.analysis_pacing(tmp_path, NOW_NS, 6, 300, 700)["reasons"] == [
            "oldest_running_overdue"
        ]
        assert recorder.analysis_pacing(tmp_path, NOW_NS, 6, 290, 700)["reasons"] == [
            "oldest_unpublished_overdue",
            "oldest_running_overdue",
        ]
        legacy = recorder.analysis_pacing(tmp_path, NOW_NS, 6, 300)
    assert state["status"] == "admitted"
    assert state["start_period_s"] == 45
    assert (state["live_running"], state["unconfirmed_analyzing"]) == (1, 0)
    assert (state["oldest_waiting_recording"], state["oldest_waiting_age_s"]) == (waiting, 290)
    assert (state["oldest_running_recording"], state["oldest_running_age_s"]) == (live, 700)
    assert legacy["reasons"] == ["oldest_unpublished_overdue"]
    assert "oldest_running_recording" not in legacy and "start_period_s" not in legacy


@pytest.mark.parametrize("status", ["analyzing", "analysis_failed", None])
def test_waiting_retry_and_orphan_still_hit_short_age_guard(tmp_path, status):
    stale = archive(tmp_path, 300, status)
    result = recorder.analysis_pacing(tmp_path, NOW_NS, 10, 300, 1200)
    assert result["oldest_waiting_recording"] == stale
    assert result["oldest_waiting_age_s"] == 300
    assert result["reasons"] == ["oldest_unpublished_overdue"]
    assert result["oldest_running_age_s"] is None and result["live_running"] == 0
    assert result["unconfirmed_analyzing"] == int(status == "analyzing")


@pytest.mark.parametrize("success", [True, False])
def test_publisher_holds_and_releases_directory_lease(tmp_path, success):
    name = archive(tmp_path, 420)
    directory = tmp_path / "recordings" / name

    def analyze(source, report):
        assert source == directory
        state = recorder.analysis_pacing(tmp_path, NOW_NS, 6, 300, 1200)
        assert (state["status"], state["live_running"]) == ("admitted", 1)
        if not success:
            raise ValueError("test failure")
        report.mkdir()
        (report / "summary.json").write_text("{}")

    result = publisher.drain(tmp_path, process=analyze)
    assert result == [(name, "published" if success else "analysis_failed")]
    assert not publisher.analysis_running(directory)
    assert not publisher.analysis_running(tmp_path / "absent")
    assert list(directory.iterdir()) == []
    state = recorder.analysis_pacing(tmp_path, NOW_NS, 6, 300, 1200)
    assert state["live_running"] == 0
    assert state["status"] == ("admitted" if success else "deferred")
