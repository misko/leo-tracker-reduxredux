import json
from threading import Barrier

from tools.publish_rooftop_minutes import drain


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
