import errno
import json
import sys
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from tools import rooftop_profile400 as recorder


def write(path, value):
    path.write_text(json.dumps(value))


def test_legacy_replay_reader_preference_and_source_validation(tmp_path, monkeypatch):
    roof = recorder.trial.roof
    source = tmp_path / "checkout/reports/area/rooftop_capture.py"
    monkeypatch.setattr(roof, "__file__", str(source))
    sibling = tmp_path / "plutosdr-fw-v065/scripts/v065"
    installed = tmp_path / "deployed/v065"
    for path in (installed, sibling):
        path.mkdir(parents=True)
        for name in roof.RELEASE_SHA256:
            (path / f"{name}.py").write_text(path.as_posix())
    monkeypatch.setattr(roof, "MANUAL_EXTENDED_SHA256", roof.source_hashes(sibling))
    monkeypatch.setattr(roof, "CHANNEL_EXTENDED_SHA256", roof.source_hashes(installed))
    monkeypatch.setattr(roof, "bind_rooftop_modules", lambda path, names: path)
    monkeypatch.delenv("PLUTO_V065_SCRIPTS", raising=False)

    assert roof.rooftop_release() == sibling
    assert roof.rooftop_release(channel_reader=installed) == installed
    monkeypatch.setenv("PLUTO_V065_SCRIPTS", str(sibling))
    assert roof.rooftop_release(channel_reader=installed) == sibling
    (installed / "capture.py").write_text("different revision")
    monkeypatch.setenv("PLUTO_V065_SCRIPTS", str(installed))
    with pytest.raises(ValueError, match="Unexpected v0.65"):
        roof.rooftop_release(channel_reader=installed)
    monkeypatch.delenv("PLUTO_V065_SCRIPTS")
    assert roof.rooftop_release(channel_reader=installed) == sibling
    assert roof.rooftop_release(channel_reader=tmp_path / "uninstalled") == sibling


def test_legacy_verification_uses_original_reader(tmp_path, monkeypatch):
    saved = {
        "schema": "spf.rooftop-continuous-id-verification/v1",
        "requested_if_hz": 1_328_046_875,
    }
    write(tmp_path / "verified.json", saved)
    calls = []

    def legacy_read(directory, if_hz):
        calls.append((directory, if_hz))
        return saved

    legacy = SimpleNamespace(_verify_reference_capture=legacy_read)
    monkeypatch.setattr(
        recorder.trial.roof, "rooftop_release", lambda *, channel_reader: (None, legacy, None)
    )
    assert recorder._verify_directory(tmp_path, tmp_path / "absent-host-tools") == saved
    assert calls == [(tmp_path, saved["requested_if_hz"])]


def test_public_verify_can_alternate_old_and_new_in_one_caller(tmp_path, monkeypatch):
    # Both released SDKs import modules named capture, verify and bench. A batch reader can
    # already have any one of them loaded (including .15). The verifier needs a fresh importer.
    originals = {name: object() for name in ("bench", "verify", "capture", "burst_profile")}
    for name, original in originals.items():
        monkeypatch.setitem(sys.modules, name, original)
    calls = []

    def worker(command, *, cwd):
        calls.append(command)
        return (tmp_path / command[5] / "verified.json").read_bytes()

    monkeypatch.setattr(recorder.subprocess, "check_output", worker)
    for name, schema in (
        ("legacy", "spf.rooftop-continuous-id-verification/v1"),
        ("profile", recorder.RECEIPT_SCHEMA),
    ):
        folder = tmp_path / name
        folder.mkdir()
        write(folder / "verified.json", {"schema": schema})
    host_tools = tmp_path / "current-host-tools"
    for folder in (tmp_path / "legacy", tmp_path / "profile", tmp_path / "legacy"):
        expected = json.loads((folder / "verified.json").read_bytes())
        assert recorder.verify_directory(folder, host_tools) == expected
        assert calls[-1] == [
            sys.executable,
            "-B",
            "-m",
            "tools.rooftop_profile400",
            "verify",
            str(folder),
            "--host-tools",
            str(host_tools),
        ]
        assert all(sys.modules[name] is original for name, original in originals.items())


def test_400_receipt_requires_independent_native_agreement(tmp_path):
    fields = {
        "schema": recorder.RECEIPT_SCHEMA,
        "serial": recorder.trial.roof.SERIAL,
        "requested_if_hz": recorder.CENTERS["xyz"],
        "actual_if_hz": 1_342_343_747,
        "gain_mode": "manual",
        "arm_to_context_closed_seconds": 2.4,
        "first_sample_sequence": 123,
    }
    call = {}

    def verify(directory, profile):
        call.update(directory=directory, config=profile)
        return fields

    api = SimpleNamespace(BurstProfile=lambda **kw: kw, verify_burst=verify)
    saved = {**fields, "arm_to_verified_seconds": 2.6}
    write(tmp_path / "verified.json", saved)
    assert recorder.verified_receipt(tmp_path, api) == saved
    assert call["directory"] == tmp_path
    assert call["config"] == dict(
        rate=60_000_000,
        bandwidth=56_000_000,
        window_ms=400,
        refill_us=25_000,
        dma_buffers=8,
        if_hz=1_342_343_750,
        gain_mode="manual",
        gain_db=30.0,
    )
    write(tmp_path / "verified.json", {**saved, "first_sample_sequence": 124})
    with pytest.raises(ValueError, match="disagrees"):
        recorder.verified_receipt(tmp_path, api)
    write(tmp_path / "verified.json", {**saved, "serial": "other"})
    with pytest.raises(ValueError, match="rooftop"):
        recorder.verified_receipt(tmp_path, api)


@pytest.mark.parametrize("channel", range(1, 5))
def test_scheduled_profile_preserves_native_geometry_and_honors_channel(channel):
    class BenchProfile:
        def __init__(self, **settings):
            vars(self).update(settings)

        def configuration(self):
            assert self.if_hz in recorder.CENTERS.values()
            return {
                "requested_if_hz": self.if_hz,
                "window_ms": self.window_ms,
                "requested_dma_buffers": self.dma_buffers,
                "refill_us": self.refill_us,
            }

        def plan(self):
            return {"configuration": self.configuration()}

    requested = recorder.id_if_hz(channel)
    assert recorder.channel_tuning(requested) == (channel, "id")
    api = SimpleNamespace(BurstProfile=BenchProfile)
    profile = recorder.qualified_profile(api, requested, "manual")
    assert profile.if_hz == requested and profile.plan()["configuration"] == dict(
        requested_if_hz=requested, window_ms=400, requested_dma_buffers=8, refill_us=25_000
    )
    with pytest.raises(ValueError, match="scheduled"):
        recorder.qualified_profile(api, requested + 1, "manual")
    assert recorder.channel_tuning(recorder.CENTERS["xyz"]) == (2, "xyz")


def test_rejected_overflow_requires_restored_refill_zero_and_exact_geometry(tmp_path):
    plan = dict(configuration={"frames": 17}, requested_iq_bytes=102_000_000)
    profile = SimpleNamespace(plan=lambda: plan, dma_buffers=8)
    failed = dict(
        schema=recorder.CAPTURE_SCHEMA,
        configuration=plan["configuration"],
        failure_stage="refill-0",
        restoration={"verified": True, "expected": {"rate": 1}, "observed": {"rate": 1}},
        error=repr(OSError(errno.EOVERFLOW, "Value too large for defined data type")),
        frames=[],
        ddr_admission=dict(
            requested_bytes=102_000_000,
            admitted_bytes=102_000_000,
            frames=17,
            requested_dma_buffers=8,
        ),
    )
    assert not recorder.rejected_overflow(tmp_path, profile)
    for overrides in (
        {"frames": [{}]},
        {"restoration": {"verified": False}},
        {"cleanup_errors": ["close failed"]},
        {"failure_stage": "close-context"},
    ):
        write(tmp_path / "capture.json", {**failed, **overrides})
        assert not recorder.rejected_overflow(tmp_path, profile)
    write(tmp_path / "capture.json", failed)
    assert recorder.rejected_overflow(tmp_path, profile)
    (tmp_path / "frame-0000.ci16").touch()
    assert not recorder.rejected_overflow(tmp_path, profile)


def test_worker_encloses_native_capture_in_supervisor_lease(tmp_path, monkeypatch):
    ledger = tmp_path / "budget.json"
    events = []
    monkeypatch.setitem(
        sys.modules,
        "pluto_plus.hardware.preflight",
        SimpleNamespace(
            verify_metadata_runtime=lambda abi: events.append(("preflight", abi)),
        ),
    )

    @contextmanager
    def child_guard(path, *, seconds):
        events.append(("enter", path, seconds))
        yield
        events.append("exit")

    def capture(directory, profile, *, budget_ledger, prior_50_pass, guard_factory):
        assert prior_50_pass == recorder.prior_path(ledger)
        with guard_factory(budget_ledger, seconds=0.425):
            events.append("native-capture")
        return {"source_capture_sha256": "abc"}

    rc = recorder.record_worker(
        tmp_path,
        ledger,
        None,
        SimpleNamespace(save=write),
        SimpleNamespace(capture_burst=capture),
        SimpleNamespace(child_guard=child_guard),
    )
    assert rc == 0
    assert events == [("preflight", 3), ("enter", ledger, 0.425), "native-capture", "exit"]
    bracket = json.loads((tmp_path / "host-utc-bracket.json").read_bytes())
    assert bracket["before_arm_utc_ns"] <= bracket["after_acquisition_close_utc_ns"]
    assert bracket["source_capture_sha256"] == "abc"


def test_tampered_module_rejected_before_import(tmp_path):
    (tmp_path / "bench.py").write_text("raise AssertionError('unexpected import')")
    with pytest.raises(ValueError, match="Unexpected bench source"):
        recorder.load_tools(tmp_path)
