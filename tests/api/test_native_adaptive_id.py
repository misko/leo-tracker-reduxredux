import hashlib
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from leo.api.adaptive_id_scans import adaptive_id_scan_router
from leo.storage.adaptive_id_scans import AdaptiveIdScanStore


def test_native_detail_history_and_integrity_checked_artifacts(tmp_path):
    store = AdaptiveIdScanStore(tmp_path)
    app = FastAPI()
    app.include_router(adaptive_id_scan_router(store))
    client = TestClient(app)
    run_id = "adaptive-id-20261206T204500Z-abcde123"
    folder = store.root / run_id
    folder.mkdir(parents=True)
    plots = ["edge-doppler.png", "candidate-timing.png", "cadence.png"]
    csv_names = ["candidate-witnesses.csv", "per-receiver-words.csv", "native-visits.csv",
                 "edge-lanes.csv", "edge-id-yield.csv"]
    files = {name: name.encode() for name in plots + csv_names}
    report = {
        "schema": "leo.adaptive-id-report/v3", "algorithm": "ADAPTID04", "run_id": run_id,
        "started_at": "2026-12-06T20:45:00Z", "status": "complete", "bank": "1-4",
        "edge": "lower", "selection_mode": "balanced", "sample_rate_hz": 10_000_000,
        "rf_bandwidth_hz": 8_000_000, "edge_ms": 20, "id_ms": 20, "gain_db": 32,
        "receiver_ids": [0, 1], "totals": {"ids": [], "measured_frames": 81},
        "native": {"id": {"repeated_candidate_count": 2, "heldout_candidate_count": 1}},
        "artifacts": plots, "downloads": csv_names,
        "artifact_sha256": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    for name, data in files.items():
        (folder / name).write_bytes(data)
    (folder / "report.json").write_text(json.dumps(report))
    base = "/api/v1/adaptive-id-scans"
    summary, = client.get(base).json()["items"]
    assert summary["native_summary"] == {"repeated_candidate_count": 2, "heldout_candidate_count": 1}
    assert "native" not in summary
    url = f"{base}/{run_id}"
    assert client.get(url).json() == report
    for name, data in files.items():
        resource = client.get(f"{url}/artifacts/{name}")
        assert resource.status_code == 200 and resource.content == data
        if name in csv_names:
            assert resource.headers["content-type"].startswith("text/csv")
            assert name in resource.headers["content-disposition"]
        else:
            assert resource.headers["content-type"] == "image/png"
        (folder / name).write_bytes(b"corrupted")
        assert client.get(f"{url}/artifacts/{name}").status_code == 503
    (folder / "private.csv").write_bytes(b"unpublished")
    assert client.get(f"{url}/artifacts/private.csv").status_code == 404
