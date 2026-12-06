import csv
import json

import pytest

from tools import adaptid04_ids as report


def test_native_run_writes_control_evidence_and_station_summary(tmp_path, monkeypatch):
    scan = tmp_path / "scan"
    segment = scan / "scan-segment-000000"
    segment.mkdir(parents=True)
    (segment / "manifest.json").write_text("{}")
    checkpoint = dict(
        state="stopped",
        fault=None,
        run_id="scan",
        durable_windows=4,
        captured_windows=4,
        sealed_segments=1,
        device_terminal=dict(delivered=4, session=123, error=0, invalid=0, skipped=0, cancelled=0),
    )
    (scan / "run.json").write_text(json.dumps(checkpoint))
    output = tmp_path / "report"
    times = [(i, i * 400000, i * 400000 + 200000) for i in range(4)]
    rows = [
        dict(visit=i, rx=rx, ch=1 + i // 2, counter=t, measured=2, word=123, wrong=456)
        for i, t, _ in times
        if i % 2
        for rx in (0, 1)
    ]
    monkeypatch.setattr(report, "score_segment", lambda *a, **kw: (times, rows))
    monkeypatch.setattr(report, "load_reader", lambda: None)
    monkeypatch.setattr(report.ids, "templates", lambda: ())
    stats = report.run(scan, output, 1)
    assert stats == json.loads((output / "id-summary.json").read_text())
    assert stats["n_id_visits"] == 2 and stats["n_id_receiver_windows"] == 4
    assert stats["strict_id_count"] == stats["heldout_candidate_count"] == 0
    assert stats["measured_starts"] == 8
    assert stats["by_channel"]["2"]["id_visits"] == 1
    assert (output / "candidate-timing.png").read_bytes().startswith(b"\x89PNG")
    with (output / "per-receiver-words.csv").open() as evidence:
        assert len(list(csv.DictReader(evidence))) == 4
    with (output / "wrong-symbol-witnesses.csv").open() as controls:
        assert not list(csv.DictReader(controls))
    # One missing receiver must invalidate the whole comparison.
    rows.pop()
    with pytest.raises(ValueError, match="missing or duplicated"):
        report.run(scan, output, 1)
