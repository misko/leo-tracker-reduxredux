import hashlib
import json

import pytest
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
    plots = ["edge-doppler.png", "candidate-timing.png", "cadence.png", "edge-id-doppler.png"]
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


@pytest.fixture
def native_doppler(tmp_path):
    store = AdaptiveIdScanStore(tmp_path)
    app = FastAPI()
    app.include_router(adaptive_id_scan_router(store))
    key = "adaptive-id-20261206T210422Z-1234abcd"
    folder = store.root / key
    folder.mkdir(parents=True)
    source = hashlib.sha256(b"capture manifest").hexdigest()
    report = {"schema": "leo.adaptive-id-report/v3", "algorithm": "ADAPTID04",
              "status": "complete", "native": {"id": {}}, "run_id": key,
              "source_manifest_sha256": source, "artifacts": ["cadence.png"], "artifact_sha256": {}}
    raw = json.dumps(report, indent=2).encode()
    (folder / "report.json").write_bytes(raw)
    png = b"backfilled plotting result"
    (folder / "edge-id-doppler.png").write_bytes(png)
    companion = {"schema": "leo.adaptid04-edge-id-doppler/v1", "run_id": key,
                 "source_manifest_sha256": source, "report_sha256": hashlib.sha256(raw).hexdigest(),
                 "png_sha256": hashlib.sha256(png).hexdigest()}
    return TestClient(app), folder, f"/api/v1/adaptive-id-scans/{key}", companion


def test_backfill_authenticates_report_and_png_without_changing_original_report(native_doppler):
    client, folder, url, companion = native_doppler
    before = (folder / "report.json").read_bytes()
    artifact = url + "/artifacts/edge-id-doppler.png"
    assert client.get(artifact).status_code == 404
    (folder / "edge-id-doppler.json").write_text(json.dumps(companion))
    detail = client.get(url).json()
    assert detail["artifacts"] == ["edge-id-doppler.png", "cadence.png"]
    assert detail["artifact_sha256"]["edge-id-doppler.png"] == companion["png_sha256"]
    response = client.get(artifact)
    assert response.headers["content-type"] == "image/png"
    assert hashlib.sha256(response.content).hexdigest() == companion["png_sha256"]
    assert (folder / "report.json").read_bytes() == before
    (folder / "edge-id-doppler.png").write_bytes(b"bad bytes")
    assert client.get(url).status_code == client.get(artifact).status_code == 503


@pytest.mark.parametrize("key", ["schema", "run_id", "source_manifest_sha256", "report_sha256", "png_sha256"])
def test_backfill_rejects_unbound_companion_fields(native_doppler, key):
    client, folder, url, companion = native_doppler
    (folder / "edge-id-doppler.json").write_text(json.dumps(companion | {key: "f" * 64}))
    assert client.get(url).status_code == 503


def test_already_sealed_png_is_authoritative_even_with_a_stale_companion(native_doppler):
    client, folder, url, companion = native_doppler
    path = folder / "report.json"
    report = json.loads(path.read_bytes())
    name = "edge-id-doppler.png"
    report["artifacts"].append(name)
    report["artifact_sha256"][name] = companion["png_sha256"]
    path.write_text(json.dumps(report))
    (folder / "edge-id-doppler.json").write_text(json.dumps(companion | {"png_sha256":"f" * 64}))
    assert client.get(url).json() == report
    assert client.get(f"{url}/artifacts/{name}").status_code == 200
