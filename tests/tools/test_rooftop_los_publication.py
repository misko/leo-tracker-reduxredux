import csv
import hashlib
import json

import pytest

from tools.backfill_rooftop_los import reconcile
from tools.rooftop_burst_replay import los_publication as pub


def write(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    raw = json.dumps(obj).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


FIRST, LATER = "20261204T123456Z-01", "20261204T123456Z-02"


def native(root, name, clock=True):
    archive = root / "recordings" / name
    archive.mkdir(exist_ok=True, parents=True)
    utc = 1800000000000000000 + (5_000_000_000 if name == LATER else 0)
    sha = write(archive / "capture.json", {"name": name})
    write(
        archive / "host-utc-bracket.json",
        dict(
            before_arm_utc_ns=utc - 1_000_000_000,
            after_acquisition_close_utc_ns=utc + 1_000_000_000,
            source_capture_sha256=sha,
        ),
    )
    source = dict(
        duration_s=1.0,
        channel=2,
        center_hz=1342343750,
        serial="test",
        tuning="xyz",
        sample_rate_hz=60_000_000,
        manifest_sha256=sha,
        view="full",
    )
    orbit = dict(
        status="position_candidate",
        norad=123,
        name="STARLINK-TEST",
        midpoint_utc_ns=utc,
        midpoint_bounds_utc_ns=list(
            pub.second_orbit.midpoint_bracket({}, utc - 1_000_000_000, utc + 1_000_000_000)[:2]
        ),
        station_sha256="a" * 64,
        catalog_sha256="b" * 64,
        element_epoch_utc_ns=utc // 10**12 * 10**12 - 10**12,
        collected_utc_ns=utc // 10**12 * 10**12 - 10**12,
        range_rate_mps=0.5,
        range_accel_mps2=0.1,
        sky_frequency_hz=11092343750,
    )
    clocks = [dict(clock=1, orbit=orbit, fields={}, slots=[])] if clock else []
    d = dict(
        schema="leo.rooftop-second-velocity-diagnostics/v1",
        recording=name,
        source_capture_sha256=sha,
        channel=2,
        clocks=clocks,
    )
    folder = root / "reports" / name
    seal = {
        pub.PRIMARY: write(folder / pub.PRIMARY, dict(source=source, clocks=clocks)),
        pub.VELOCITY: write(folder / pub.VELOCITY, d),
        "summary.json": write(folder / "summary.json", {}),
        "full/fullsamp05.json": write(folder / "full/fullsamp05.json", {}),
    }
    write(folder / "sha256.json", seal)
    return d, source


def dummy_plots(path, *_):
    for name in pub.contract.ASSETS:
        if name.endswith(".png"):
            (path / name.split("/")[1]).write_bytes(b"plot")


def test_late_prior_reconciles_without_touching_the_parent(tmp_path, monkeypatch):
    monkeypatch.setattr(pub.los_plots, "render", dummy_plots)
    (tmp_path / "work").mkdir()
    (tmp_path / "recordings" / FIRST).mkdir(parents=True)
    native(tmp_path, LATER)
    folder = tmp_path / "reports" / LATER
    digests = (folder / "sha256.json").read_bytes()
    pub.mark_pending(tmp_path, LATER)
    reconcile(tmp_path)
    assert pub.pending_marker(tmp_path, LATER).exists()
    native(tmp_path, FIRST)
    reconcile(tmp_path)
    assert not pub.pending_marker(tmp_path, LATER).exists()
    supplement = tmp_path / "reports" / pub.contract.DIRECTORY / LATER
    doc = json.loads((supplement / pub.contract.MANIFEST).read_bytes())
    assert doc["history"]["status"] == "complete" and FIRST in doc["history"]["inputs"]
    pub.contract.validate_bundle(
        json.loads((supplement / "bundle.json").read_bytes()), LATER, json.loads(digests)
    )
    assert (folder / "sha256.json").read_bytes() == digests
    assert pub.supplement(tmp_path, LATER) == "existing"
    (supplement / pub.contract.CSV).write_text("bad")
    with pytest.raises(ValueError, match="changed"):
        pub.supplement(tmp_path, LATER)


def test_no_clock_export_keeps_utc_and_empty_values(tmp_path, monkeypatch):
    monkeypatch.setattr(pub.los_plots, "render", dummy_plots)
    native(tmp_path, LATER, clock=False)
    assert pub.supplement(tmp_path, LATER) == "published"
    folder = tmp_path / "reports" / pub.contract.DIRECTORY / LATER
    with (folder / pub.contract.CSV).open() as fp:
        rows = list(csv.DictReader(fp))
    assert len(rows) == 1 and tuple(rows[0]) == pub.contract.CSV_FIELDS
    assert (
        rows[0]["scan_status"] == "no_clock" and rows[0]["midpoint_utc_ns"] == "1800000005000000000"
    )
    assert rows[0]["change_preamble_mps"] == rows[0]["clock"] == ""
    assert set(row.name for row in (folder / "full").iterdir()) == {
        v.split("/")[1] for v in pub.contract.ASSETS
    }


def test_tampered_prior_is_excluded(tmp_path):
    native(tmp_path, FIRST)
    d, _ = native(tmp_path, LATER)
    (tmp_path / "reports" / FIRST / pub.VELOCITY).write_text("{}")
    prior, history = pub.history(tmp_path, LATER, d)
    assert (
        not prior
        and history["status"] == "partial"
        and history["rejected"][0]["recording"] == FIRST
    )
