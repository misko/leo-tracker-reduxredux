import gzip
import hashlib
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from leo.api.adaptive_id_scans import adaptive_id_scan_router
from leo.storage.adaptive_id_scans import AdaptiveIdScanStore


def resource(sequence):
    return f"adaptive-id-20261206T10250{sequence}Z-1234abcd"


def write_report(store, sequence):
    run_id = resource(sequence)
    folder = store.root / run_id
    folder.mkdir(parents=True)
    data = {
        "schema": "leo.adaptive-id-report/v1",
        "run_id": run_id,
        "started_at": "2026-12-06T10:25:01Z",
        "status": "complete",
        "bank": "1-4",
        "edge": "lower",
        "selection_mode": "balanced",
        "sample_rate_hz": 10_000_000,
        "rf_bandwidth_hz": 8_000_000,
        "gain_db": 40,
        "edge_ms": 120,
        "id_ms": 240,
        "totals": {"ids": [0], "measured_frames": 13},
        "channels": [],
        "visits": [],
        "artifacts": ["timeline.png"],
        "artifact_sha256": {"timeline.png": hashlib.sha256(b"\x89PNG\r\n\x1a\n").hexdigest()},
    }
    (folder / "report.json").write_text(json.dumps(data))
    (folder / "timeline.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    return data


def api(store):
    application = FastAPI()
    application.include_router(adaptive_id_scan_router(store))
    return TestClient(application)


URL = "/api/v1/adaptive-id-scans"


def test_index_paginates_completed_publications_and_detail_preserves_zero_id(tmp_path):
    store = AdaptiveIdScanStore(tmp_path)
    client = api(store)
    assert client.get(URL).json() == {"items": [], "next_before": None}
    first = write_report(store, 1)
    last = write_report(store, 3)
    (store.root / resource(2)).mkdir()
    page = client.get(URL, params={"limit": 1})
    (item,) = page.json()["items"]
    assert item["run_id"] == last["run_id"] and "visits" not in item
    assert page.json()["next_before"] == last["run_id"]
    next_page = client.get(URL, params={"before": last["run_id"]}).json()
    assert [r["run_id"] for r in next_page["items"]] == [first["run_id"]]
    assert next_page["next_before"] is None
    assert client.get(f"{URL}/{first['run_id']}").json() == first
    assert client.get(f"{URL}/{resource(2)}").status_code == 404


def test_serves_only_published_pngs_and_fails_closed_on_identity_or_symlinks(tmp_path):
    store = AdaptiveIdScanStore(tmp_path)
    report = write_report(store, 1)
    key = report["run_id"]
    folder = store.root / key
    client = api(store)
    page = f"{URL}/{key}"
    image = client.get(f"{page}/artifacts/timeline.png")
    assert image.headers["content-type"] == "image/png"
    assert image.content == b"\x89PNG\r\n\x1a\n"
    (folder / "timeline.png").write_bytes(b"damaged")
    assert client.get(f"{page}/artifacts/timeline.png").status_code == 503
    for name in ("yield.png", "run.json", "pair-00000-id.ci16"):
        (folder / name).write_bytes(b"private")
        assert client.get(f"{page}/artifacts/{name}").status_code == 404
    (folder / "timeline.png").unlink()
    (folder / "timeline.png").symlink_to(folder / "pair-00000-id.ci16")
    assert client.get(f"{page}/artifacts/timeline.png").status_code == 404
    (folder / "report.json").write_text(json.dumps(dict(report, run_id=resource(2))))
    assert client.get(page).status_code == 503
    assert client.get(URL, params={"limit": 0}).status_code == 422
    assert client.get(f"{URL}/invalid").status_code == 422
    assert client.post(URL).status_code == 405


def test_dual_reports_share_history_with_single_receiver_scans(tmp_path):
    store = AdaptiveIdScanStore(tmp_path)
    old = write_report(store, 1)
    dual = write_report(store, 2) | {"schema": "leo.adaptive-id-report/v2", "receiver_ids": [0, 1]}
    (store.root / dual["run_id"] / "report.json").write_text(json.dumps(dual))
    client = api(store)
    assert client.get(f"{URL}/{dual['run_id']}").json() == dual
    items = client.get(URL).json()["items"]
    assert items[0]["receiver_ids"] == [0, 1]
    assert items[1]["run_id"] == old["run_id"] and "receiver_ids" not in items[1]


def test_publishes_doppler_only_for_the_bound_capture_and_verified_image(tmp_path):
    store = AdaptiveIdScanStore(tmp_path)
    report = write_report(store, 1)
    key = report["run_id"]
    folder = store.root / key
    source = hashlib.sha256(b"this capture").hexdigest()
    report["source_manifest_sha256"] = source
    original = json.dumps(report)
    (folder / "report.json").write_text(original)
    client = api(store)
    page = f"{URL}/{key}"
    name = "adaptid03-doppler.png"
    plot = b"verified figure"
    (folder / name).write_bytes(plot)
    assert client.get(f"{page}/artifacts/{name}").status_code == 404
    publication = {
        "schema": "leo.adaptid03-doppler/v1", "run_id": key,
        "source_manifest_sha256": source, "png_sha256": hashlib.sha256(plot).hexdigest(),
    }
    path = folder / "adaptid03-doppler.json"
    path.write_text(json.dumps(publication))
    assert client.get(page).json()["artifacts"] == [name, "timeline.png"]
    image = client.get(f"{page}/artifacts/{name}")
    assert image.content == plot and image.headers["content-type"] == "image/png"
    assert (folder / "report.json").read_text() == original
    (folder / name).write_bytes(b"different")
    assert client.get(f"{page}/artifacts/{name}").status_code == 503
    path.write_text(json.dumps(publication | {"source_manifest_sha256": "0" * 64}))
    assert client.get(page).status_code == 503


@pytest.mark.parametrize("algorithm", ["ADAPTID01", "ADAPTID02"])
def test_serves_versioned_sealed_plots_and_compressed_measurements(tmp_path, algorithm):
    store = AdaptiveIdScanStore(tmp_path)
    report = write_report(store, 1)
    key = report["run_id"]
    folder = store.root / key
    client = api(store)
    prefix = f"{URL}/{key}/artifacts"
    version = algorithm.lower()
    name = f"{version}-evidence.json.gz"
    plots = (f"{version}-phase.png", f"{version}-bits.png")
    data = gzip.compress(b'{"fold":0}')
    (folder / name).write_bytes(data)
    assert client.get(f"{prefix}/{name}").status_code == 404
    report.update(algorithm=algorithm, downloads=[name])
    report["artifact_sha256"][name] = hashlib.sha256(data).hexdigest()
    for plot in plots:
        (folder / plot).write_bytes(b"png")
        report["artifacts"].append(plot)
        report["artifact_sha256"][plot] = hashlib.sha256(b"png").hexdigest()
    (folder / "report.json").write_text(json.dumps(report))
    assert client.get(URL).json()["items"][0]["algorithm"] == algorithm
    other_version = "adaptid01" if version == "adaptid02" else "adaptid02"
    assert client.get(f"{prefix}/{other_version}-evidence.json.gz").status_code == 404
    for plot in plots:
        response = client.get(f"{prefix}/{plot}")
        assert response.headers["content-type"] == "image/png" and response.content == b"png"
    archive = client.get(f"{prefix}/{name}")
    assert archive.headers["content-type"] == "application/gzip"
    assert archive.headers["content-disposition"] == f'attachment; filename="{key}-{name}"'
    assert gzip.decompress(archive.content) == b'{"fold":0}'
    (folder / name).write_bytes(data[:-1])
    assert client.get(f"{prefix}/{name}").status_code == 503
