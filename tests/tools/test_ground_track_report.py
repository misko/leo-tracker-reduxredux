import hashlib
import json

import pytest

from leo.contracts import rooftop_ground_tracks as contract
from tools import backfill_rooftop_ground_tracks as backfill
from tools.rooftop_burst_replay import ground_track_report as maps


def test_report_publishes_only_supported_maps(tmp_path, monkeypatch):
    rows = {
        1: dict(
            clock=1,
            status="position_candidate",
            tle_agreement=dict(
                status="unavailable",
                reason="Fewer than 100 matched distinct historical peer spacecraft",
            ),
        ),
        2: dict(clock=2, status="unavailable", reason="ambiguous"),
    }

    def build(recording, primary, orbit_rows, *, catalog_reader, motion_ledgers):
        assert motion_ledgers == {1: {"motion": 1}}
        return rows

    monkeypatch.setattr(maps.ground_track, "build", build)

    def render(directory, name, clock):
        assert name == "recording" and clock["clock"] == 1
        return {
            "global": "clock-01-ground-track-global.png",
            "local": "clock-01-ground-track-local.png",
        }

    monkeypatch.setattr(maps.ground_track_maps, "render", render)
    primary = dict(
        algorithm_name="FULLSAMP05",
        source=dict(duration_s=1),
        clocks=[dict(clock=1, motion_artifact="clock-01-fullsamp04-motion.json"), dict(clock=2)],
    )
    result = maps.publish(
        tmp_path,
        tmp_path / "recording",
        primary,
        rows,
        catalog_reader=None,
        motion_reader=lambda _: {"motion": 1},
    )
    assert json.loads((tmp_path / "ground-tracks.json").read_bytes()) == result
    assert result["clocks"][0]["local_png"] == "clock-01-ground-track-local.png"
    assert "global_png" not in result["clocks"][1]
    assert (
        json.loads((tmp_path / "clock-02-ground-track.json").read_bytes())["reason"] == "ambiguous"
    )


@pytest.mark.parametrize("reason", ["catalog read failed", "calibration read failed"])
def test_transient_dependency_failure_prevents_publication_then_succeeds(
    tmp_path, monkeypatch, reason
):
    item = dict(clock=1, status="id_confirmed")
    if reason.startswith("catalog"):
        item.update(status="unavailable", reason=reason)
    else:
        item["tle_agreement"] = dict(
            status="unavailable", reason=reason, reason_code="table_unavailable"
        )
    monkeypatch.setattr(maps.ground_track, "build", lambda *a, **k: {1: item})
    monkeypatch.setattr(
        maps.ground_track_maps,
        "render",
        lambda *a: {
            "global": "clock-01-ground-track-global.png",
            "local": "clock-01-ground-track-local.png",
        },
    )
    primary = dict(algorithm_name="FULLSAMP05", source=dict(duration_s=1), clocks=[dict(clock=1)])
    args = (tmp_path, tmp_path / "recording", primary, {1: dict(status="id_confirmed")})
    unavailable = {
        1: {
            "status": "unavailable",
            "reason_code": "orbital_input_unavailable",
            "reason": "offline",
        }
    }
    with pytest.raises(ValueError, match="offline"):
        maps.publish(*args[:3], unavailable, catalog_reader=None, motion_reader=None)
    with pytest.raises(ValueError, match=reason):
        maps.publish(*args, catalog_reader=None, motion_reader=None)
    assert not (tmp_path / "ground-tracks.json").exists()
    item.clear()
    item.update(clock=1, status="id_confirmed", tle_agreement={"status": "available"})
    result = maps.publish(*args, catalog_reader=None, motion_reader=None)
    assert result["clocks"][0]["status"] == "id_confirmed"


def test_historical_no_clock_is_separate_bound_and_idempotent(tmp_path):
    burst = "20261204T230000Z-03"
    report = tmp_path / "reports" / burst
    (report / "full").mkdir(parents=True)
    (tmp_path / "states").mkdir()
    seal = {}

    def file(name, doc):
        raw = json.dumps(doc).encode()
        (report / name).write_bytes(raw)
        seal[name] = hashlib.sha256(raw).hexdigest()

    source = dict(duration_s=1, manifest_sha256="a" * 64)
    file(
        "summary.json",
        dict(
            schema="leo.rooftop-second-fullsamp/v3",
            source=source,
            views={"full": {"algorithm_name": "FULLSAMP05", "clocks": []}},
        ),
    )
    file("full/fullsamp05.json", {})
    file("full/fullsamp.json", dict(algorithm_name="FULLSAMP05", source=source, clocks=[]))
    file(
        "full/velocity-diagnostics.json",
        dict(recording=burst, source_capture_sha256="a" * 64, clocks=[]),
    )
    seal_bytes = json.dumps(seal).encode()
    (report / "sha256.json").write_bytes(seal_bytes)
    (tmp_path / "states" / (burst + ".json")).write_text(
        json.dumps(dict(status="verified", capture_manifest_sha256="a" * 64))
    )
    assert backfill.supplement(tmp_path, burst) == "published"
    assert backfill.supplement(tmp_path, burst) == "existing"
    assert (report / "sha256.json").read_bytes() == seal_bytes
    dest = tmp_path / "reports/.ground-tracks-v1" / burst
    manifest = dest / "full/ground-tracks.json"
    assert json.loads(manifest.read_bytes())["status"] == "no_clock"
    (report / "sha256.json").write_text(json.dumps(dict(reversed(seal.items())), indent=2))
    assert backfill.supplement(tmp_path, burst) == "existing"
    file("full/velocity-diagnostics.json", {"revision": 2})
    (report / "sha256.json").write_text(json.dumps(seal))
    with pytest.raises(ValueError, match="parent report"):
        backfill.supplement(tmp_path, burst)
    (report / "sha256.json").write_bytes(seal_bytes)
    manifest.write_text("{}")
    with pytest.raises(ValueError, match="digest mismatch"):
        backfill.supplement(tmp_path, burst)


@pytest.mark.parametrize("missing", ["json", "global_png", "local_png"])
def test_backfill_requires_all_declared_files(tmp_path, missing):
    names = contract.filenames(1)
    (tmp_path / "full").mkdir()
    manifest = dict(
        schema="leo.rooftop-ground-tracks/v1",
        recording="burst",
        algorithm_name="FULLSAMP05",
        status="analyzed",
        clocks=[dict(clock=1, status="id_confirmed", **names)],
    )
    data = json.dumps(manifest).encode()
    (tmp_path / contract.MANIFEST).write_bytes(data)
    assets = {"full/" + name: "a" * 64 for name in names.values()}
    assets[contract.MANIFEST] = backfill.digest(data)
    del assets["full/" + names[missing]]
    with pytest.raises(ValueError, match="file set"):
        backfill.verify_maps(tmp_path, "burst", [dict(clock=1)], assets, supplement=True)
