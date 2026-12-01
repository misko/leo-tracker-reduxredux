import hashlib
import json
from pathlib import Path

from fastapi.testclient import TestClient

from leo.api.app import create_app
from leo.api.production import ProductionSettings, create_production_app
from leo.presentation.fixtures import build_fixture_repository
from leo.storage.minute_bursts import MinuteBurstStore

ID = "20261129T180103Z-01"


def save(root: Path, name: str, document):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps(document).encode() if not isinstance(document, bytes) else document)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def client(root):
    return TestClient(
        create_app(
            build_fixture_repository(root), artifact_root=root, minute_bursts=MinuteBurstStore(root)
        )
    )


def publish_state(root, key, status, **fields):
    save(
        root,
        f"states/{key}.json",
        {
            "id": key,
            "status": status,
            "attempts": 1,
            "scheduled_utc_ns": 500,
            **fields,
        },
    )


def test_running_production_api_discovers_new_random_frame_png(tmp_path):
    for relative in ("qualification/trusted-campaigns", "recordings", "web"):
        (tmp_path / relative).mkdir(parents=True)
    settings = ProductionSettings(
        database_url="postgresql+psycopg://unused@127.0.0.1:1/unused",
        bulk_root=tmp_path,
        static_directory=tmp_path / "web",
        tle_root=tmp_path / "tle",
    )
    root = tmp_path / "rooftop-minute"
    url = "/api/v1/minute-bursts"
    png = "random-linear-fits.png"
    data = b"\x89PNG\r\n\x1a\n"
    with TestClient(create_production_app(settings)) as http:
        assert http.get(url).json()["items"] == []
        publish_state(root, ID, "verified", capture_manifest_sha256="source")
        save(
            root,
            f"recordings/{ID}/verified.json",
            dict(
                source_capture_sha256="source",
                frames=8,
                sample_rate_hz=60_000_000,
                actual_if_hz=1_328_046_872,
                rf_bandwidth_hz=56_000_000,
                samples_per_rx=12_000_000,
                iq_bytes=48_000_000,
                gain_mode="manual",
                witness={"iq_file": "frame-0008.ci16"},
            ),
        )
        digest = save(root, f"reports/{ID}/{png}", data)
        save(
            root,
            f"reports/{ID}/summary.json",
            {
                "source": {"manifest_sha256": "source"},
                "status": "no_clock",
                "artifacts": [
                    {"name": png, "kind": "png", "sha256": digest, "byte_count": len(data)}
                ],
            },
        )
        assert http.get(url).json()["items"][0]["id"] == ID
        image = http.get(f"{url}/{ID}/artifacts/{png}")
        assert image.status_code == 200 and image.headers["content-type"] == "image/png"
        assert image.content == data


def test_keyset_history_and_expired_and_unlimited_schedule(tmp_path):
    http = client(tmp_path)
    path = "/api/v1/minute-bursts"
    assert http.get(path).json()["items"] == []
    keys = ["20261129T180000Z", ID, ID[:-1] + "2", ID[:-1] + "3"]
    for key in keys:
        publish_state(tmp_path, key, "skipped")
    save(tmp_path, "control.json", {"enabled": True, "expires_utc_ns": 1})
    page = http.get(path + "?limit=2").json()
    assert not page["schedule"]["active"] and page["next_before"] == keys[2]
    assert [i["id"] for i in page["items"]] == keys[::-1][:2]
    save(tmp_path, "control.json", {"enabled": True, "expires_utc_ns": None})
    page = http.get(path + "?limit=2&before=" + keys[2]).json()
    assert [i["id"] for i in page["items"]] == [ID, keys[0]]
    assert page["schedule"]["active"] and page["next_before"] is None
    assert http.get(path + "/not-an-id").status_code == 422


def test_motion_history_preserves_clock_identity_and_only_serves_registered_outputs(tmp_path):
    root = "reports/" + ID
    http = client(tmp_path)
    base = "/api/v1/minute-bursts"
    manifest = "source"
    publish_state(tmp_path, ID, "verified", capture_manifest_sha256=manifest)
    save(
        tmp_path,
        f"recordings/{ID}/verified.json",
        dict(
            source_capture_sha256=manifest,
            actual_if_hz=1_328_046_872,
            gain_mode="manual",
            frames=8,
            sample_rate_hz=60_000_000,
            rf_bandwidth_hz=56_000_000,
            samples_per_rx=12_000_000,
            iq_bytes=48_000_000,
            witness={"iq_file": "frame-0008.ci16"},
        ),
    )
    motion = dict(
        method="random-frame-xy-motion-v1",
        status="measured",
        measured_clocks=1,
        supported_by_clock=[dict(clock=2, x=26, y=0)],
    )
    prior = {
        **motion,
        "method": "all64-velocity-prior-v1",
        "supported_by_clock": [dict(clock=2, x=30, y=4)],
    }
    assets = []
    for filename, data in [
        ("clock-02-xy-motion.png", b"PNG"),
        ("clock-02-xy-motion.json", b"{}"),
        ("clock-02-velocity-bits.png", b"bits"),
        ("clock-02-velocity-folds.png", b"folds"),
        ("clock-02-velocity-prior.json", b"{}"),
    ]:
        sha = save(tmp_path, f"{root}/{filename}", data)
        assets.append(
            dict(name=filename, kind=filename.split(".")[-1], byte_count=len(data), sha256=sha)
        )
    summary = dict(
        source={"manifest_sha256": manifest},
        status="analyzed",
        artifacts=assets,
        xy_motion=motion,
        velocity_prior=prior,
        clocks=[dict(clock=2, xy_motion={"status": "analyzed"})],
    )
    save(tmp_path, root + "/summary.json", summary)
    item = http.get(base).json()["items"][0]
    assert item["xy_motion"] == motion and "clocks" not in item
    assert item["velocity_prior"] == prior
    for stem in ("bits", "folds"):
        response = http.get(f"{base}/{ID}/artifacts/clock-02-velocity-{stem}.png")
        assert response.headers["content-type"] == "image/png" and response.content == stem.encode()
    assert http.get(f"{base}/{ID}").json()["report"]["clocks"] == summary["clocks"]
    assert (
        http.get(f"{base}/{ID}/artifacts/clock-02-xy-motion.png").headers["content-type"]
        == "image/png"
    )
    assert http.get(f"{base}/{ID}/artifacts/clock-02-xy-motion.json").json() == {}
    save(tmp_path, f"{root}/clock-02-xy-motion.png", b"changed")
    assert http.get(f"{base}/{ID}/artifacts/clock-02-xy-motion.png").status_code == 503


def test_verified_recording_moves_through_analysis_then_serves_only_attested_files(tmp_path):
    http = client(tmp_path)
    base = "/api/v1/minute-bursts/" + ID
    raw, reports = "recordings/" + ID, "reports/" + ID
    cap = save(tmp_path, f"{raw}/capture.json", {"frames": 1})
    iq = save(tmp_path, f"{raw}/frame-0000.ci16", b"capture")
    wit = save(tmp_path, f"{raw}/frame-0001.ci16", b"witness")
    save(
        tmp_path,
        f"{raw}/verified.json",
        dict(
            source_capture_sha256=cap,
            frames=1,
            actual_if_hz=1_328_046_872,
            sample_rate_hz=60_000_000,
            rf_bandwidth_hz=56_000_000,
            samples_per_rx=12_000_000,
            iq_bytes=48_000_000,
            gain_mode="manual",
            iq_sha256=[iq],
            witness={"iq_file": "frame-0001.ci16", "iq_sha256": wit},
        ),
    )
    publish_state(tmp_path, ID, "verified", capture_manifest_sha256=cap, window_index=1)
    historical = http.get(base).json()
    assert historical["status"] == "pending_analysis"
    assert historical["channel"] == 2 and historical["planned_channel"] is None
    save(tmp_path, f"work/{ID}.json", {"status": "analysis_failed", "error": "incomplete buffer"})
    assert http.get(base).json()["message"] == "incomplete buffer"
    data = b"\x89PNG\r\n\x1a\n"
    sha = save(tmp_path, f"{reports}/overview.png", data)
    report = dict(
        status="no_clock",
        source={"manifest_sha256": cap},
        reason="No frame clock",
        clocks=[],
        clock_count=0,
        accepted_frames=0,
        stable_x_bits=0,
        artifacts=[
            {
                "name": "overview.png",
                "label": "Frame search",
                "kind": "png",
                "sha256": sha,
                "byte_count": len(data),
            }
        ],
    )
    save(tmp_path, f"{reports}/summary.json", report)
    assert http.get(base).json()["status"] == "no_clock"
    assert http.get(base).json()["recording"]["science_files"] == ["frame-0000.ci16"]
    assert http.get(base + "/artifacts/overview.png").content == data
    assert http.get(base + "/raw/frame-0000.ci16").content == b"capture"
    assert http.get(base + "/raw/frame-0001.ci16").content == b"witness"
    assert http.get(base + "/raw/frame-0009.ci16").status_code == 404
    assert http.get(base + "/artifacts/secret.json").status_code == 404
    save(tmp_path, f"{raw}/frame-0000.ci16", b"changed")
    assert http.get(base + "/raw/frame-0000.ci16").status_code == 503
    (tmp_path / reports / "overview.png").unlink()
    (tmp_path / reports / "overview.png").symlink_to(tmp_path / raw / "frame-0000.ci16")
    assert http.get(base + "/artifacts/overview.png").status_code == 503
    save(
        tmp_path, f"{reports}/summary.json", {**report, "source": {"manifest_sha256": "different"}}
    )
    assert http.get(base).status_code == 503


def test_channel_history_identifies_measured_tuning_independently_of_plan(tmp_path):
    http = client(tmp_path)
    root = "/api/v1/minute-bursts"
    targets = [
        (1, 1_078_046_875),
        (2, 1_328_046_875),
        (3, 1_578_046_875),
        (4, 1_828_046_875),
        (None, 1_090_000_000),
        (None, None),
    ]
    windows = []
    for index, (_, target) in enumerate(targets):
        key = f"20261129T180{index}00Z-01"
        windows.append(key)
        publish_state(
            tmp_path,
            key,
            "verified",
            capture_manifest_sha256=key,
            plan_id="example",
            plan_ordinal=index,
            planned_channel=4,
            planned_if_hz=1_828_046_875,
        )
        receipt = {"source_capture_sha256": key, "gain_mode": "manual"}
        if target is not None:
            receipt["actual_if_hz"] = target - 3
        save(tmp_path, f"recordings/{key}/verified.json", receipt)
    publish_state(tmp_path, ID, "skipped", planned_channel=3, planned_if_hz=1_578_046_875)
    rows = {r["id"]: r for r in http.get(root).json()["items"]}
    for index, (key, (channel, target)) in enumerate(zip(windows, targets, strict=True)):
        assert rows[key]["channel"] == channel
        assert rows[key]["actual_if_hz"] == (target - 3 if target else None)
        assert rows[key]["planned_channel"] == 4
        assert (rows[key]["plan_id"], rows[key]["plan_ordinal"]) == ("example", index)
    assert rows[ID]["channel"] is None and rows[ID]["actual_if_hz"] is None
    assert (rows[ID]["planned_channel"], rows[ID]["planned_if_hz"]) == (3, 1_578_046_875)
    assert rows[ID]["plan_id"] is None and rows[ID]["plan_ordinal"] is None


def test_quality_history_and_bound_supplement(tmp_path):
    http = client(tmp_path)
    base = "/api/v1/minute-bursts"
    publish_state(tmp_path, ID, "verified", capture_manifest_sha256="source")
    report = dict(source={"manifest_sha256": "source"}, status="no_clock", artifacts=[])
    sha = save(tmp_path, f"reports/{ID}/summary.json", report)
    q = dict(
        schema="leo.rooftop-minute-quality/v1",
        manifest_sha256="source",
        diagnosis="No pairs",
        rf_dbfs=-15.3,
        preamble_sinr_db=None,
        seed_pairs=0,
        stages=[],
    )
    supplement = f"reports/.quality-v1/{ID}.json"
    save(tmp_path, supplement, {"summary_sha256": sha, "quality": q})
    summary = http.get(base).json()["items"][0]["quality"]
    assert summary["rf_dbfs"] == -15.3 and summary["preamble_sinr_db"] is None
    assert "stages" not in summary
    save(tmp_path, supplement, {"summary_sha256": "changed", "quality": q})
    assert http.get(base).status_code == 503
    payload = json.dumps(q).encode()
    digest = save(tmp_path, f"reports/{ID}/quality.json", payload)
    report["artifacts"] = [dict(name="quality.json", sha256=digest, byte_count=len(payload))]
    save(tmp_path, f"reports/{ID}/summary.json", report)
    assert http.get(base).json()["items"][0]["quality"] == summary
    save(tmp_path, f"reports/{ID}/quality.json", b"{}")
    assert http.get(base).status_code == 503


def test_gain_comes_from_bound_receipt_and_plan_survives_failed_attempts(tmp_path):
    http = client(tmp_path)
    base = "/api/v1/minute-bursts"
    manual, slow, failed = (ID[:-1] + str(i) for i in (1, 2, 3))
    for key, mode in [(manual, "manual"), (slow, "slow_attack")]:
        fields = {} if mode == "manual" else {"planned_gain_mode": mode}
        publish_state(tmp_path, key, "verified", capture_manifest_sha256=key, **fields)
        save(
            tmp_path,
            f"recordings/{key}/verified.json",
            {
                "source_capture_sha256": key,
                "gain_mode": mode,
                **({"manual_gain_db": 30} if mode == "manual" else {}),
            },
        )
    publish_state(tmp_path, failed, "failed", planned_gain_mode="slow_attack")
    rows = {r["id"]: r for r in http.get(base).json()["items"]}
    assert rows[manual]["gain_mode"] == "manual" and rows[manual]["manual_gain_db"] == 30
    assert rows[manual]["planned_gain_mode"] is None
    assert rows[slow]["gain_mode"] == "slow_attack" and rows[slow]["manual_gain_db"] is None
    assert rows[failed]["gain_mode"] is None and rows[failed]["planned_gain_mode"] == "slow_attack"
    save(tmp_path, f"recordings/{slow}/verified.json", {"source_capture_sha256": "other"})
    assert http.get(base).status_code == 503
