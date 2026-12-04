import errno
import json
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from tools import fixed_xyz_second as second
from tools import record_rooftop_minute as scanner
from tools import rooftop_fleet_context as fleet
from tools.rooftop_burst_replay import recovery_report


@pytest.mark.parametrize("requested_bandwidth", [56_000_000, 49_680_000])
def test_scheduled_direct_uses_native_guard_and_writes_verified_receipt(
    tmp_path, monkeypatch, requested_bandwidth
):
    stage, ledger = tmp_path / "window", tmp_path / "budget.json"
    bench = SimpleNamespace(SERIAL=scanner.trial.roof.SERIAL)
    radio, guard, calls = object(), object(), []

    def record(
        directory,
        selected_ledger,
        station,
        capture,
        guard_factory,
        *,
        requested_if_hz,
        rf_bandwidth_hz,
    ):
        assert requested_if_hz == scanner.DIRECT_XYZ_IF_HZ
        assert rf_bandwidth_hz == requested_bandwidth
        assert (directory, selected_ledger, station, capture, guard_factory) == (
            stage,
            ledger,
            bench,
            radio,
            guard,
        )
        directory.mkdir()
        calls.append("captured")

    def verify(directory, *, expected_serial):
        assert calls == ["captured"] and directory == stage and expected_serial == bench.SERIAL
        return {"verified": True}

    monkeypatch.setattr(second, "record_direct", record)
    monkeypatch.setattr(second, "verify", verify)
    for mode, channel in (("manual", 1), ("slow_attack", 2)):
        with pytest.raises(ValueError, match="one-second rooftop"):
            second.record_scheduled(stage, ledger, bench, radio, guard, mode=mode, channel=channel)
    assert not stage.exists()
    receipt = second.record_scheduled(
        stage,
        ledger,
        bench,
        radio,
        guard,
        mode="manual",
        channel=2,
        requested_if_hz=scanner.DIRECT_XYZ_IF_HZ,
        rf_bandwidth_hz=requested_bandwidth,
    )
    assert receipt["verified"] and json.loads((stage / "verified.json").read_bytes()) == receipt


@pytest.mark.parametrize(
    ("changes", "retry"),
    [
        ({}, True),
        ({"failure_stage": "open", "buffer_closed_monotonic_ns": None}, True),
        ({"failure_stage": "restore"}, False),
        ({"buffer_closed_monotonic_ns": None}, False),
        ({"context_closed_monotonic_ns": None}, False),
        ({"restoration": {"verified": False}}, False),
        ({"configuration": {"serial": "other"}}, False),
    ],
)
def test_scheduled_direct_retries_only_restored_native_overflows(
    tmp_path, monkeypatch, changes, retry
):
    stage = tmp_path / "window"
    bench = SimpleNamespace(SERIAL=scanner.trial.roof.SERIAL)
    manifest = dict(
        schema=second.CAPTURE_SCHEMA,
        configuration={"serial": bench.SERIAL},
        errno=errno.EOVERFLOW,
        failure_stage="refill-7",
        buffer_closed_monotonic_ns=100,
        context_closed_monotonic_ns=200,
        restoration={"verified": True, "expected": {"mode": "rx"}, "observed": {"mode": "rx"}},
    )

    def overflow(*args, requested_if_hz, rf_bandwidth_hz):
        assert requested_if_hz == scanner.XYZ_IF_HZ
        assert rf_bandwidth_hz == 56_000_000
        stage.mkdir()
        second.write_json(stage / "capture.json", {**manifest, **changes})
        raise OSError(errno.EOVERFLOW, "test DMA overflow")

    monkeypatch.setattr(second, "record_direct", overflow)
    with pytest.raises(OSError) as result:
        second.record_scheduled(
            stage, tmp_path / "budget", bench, object(), object(), mode="manual", channel=2
        )
    assert isinstance(result.value, second.RestoredOverflow) is retry
    assert not (stage / "verified.json").exists()


@pytest.fixture
def station(tmp_path, monkeypatch):
    bench = SimpleNamespace(
        SERIAL="bench",
        initialize=lambda path: second.write_json(path, {}),
        ledger_lock=lambda path: nullcontext(),
        utc=lambda: "closed",
        save=second.write_json,
    )
    monkeypatch.setattr(second, "load_station", lambda scripts, name: (bench, None, None, None))
    monkeypatch.setattr(second.shutil, "disk_usage", lambda path: SimpleNamespace(free=10**12))
    return tmp_path / "new-run"


def test_journal_preserves_failed_and_retried_windows_and_closes_rf_before_decode(
    station, monkeypatch
):
    outcomes = iter(("no_slot", "verified", "restored_overflow", "verified"))

    def capture(directory, *args):
        pending = json.loads((station / "run.json").read_bytes())["attempts"][-1]
        assert (pending["directory"], pending["outcome"]) == (directory.name, "requested")
        return {"outcome": next(outcomes)}

    decoded = []

    def decode(recording, output, name):
        assert json.loads((station / "budget.json").read_bytes())["closed_utc"]
        decoded.append((recording.name, output.name, name))

    monkeypatch.setattr(second, "_attempt", capture)
    monkeypatch.setattr(second, "_decode", decode)
    journal = second.collect(station, windows=2)
    assert journal["status"] == "complete"
    assert [r["try_number"] for r in journal["attempts"]] == [1, 2, 1, 2]
    assert decoded == [
        (name, name + "-analysis", "development") for name in ("attempt-002", "attempt-004")
    ]
    assert journal == json.loads((station / "run.json").read_bytes())


def test_unverified_hardware_cleanup_stops_retries_and_logs(station, monkeypatch):
    def failure(*args):
        raise RuntimeError("uncertain restoration")

    monkeypatch.setattr(second, "_attempt", failure)
    monkeypatch.setattr(second, "_decode", lambda *a: pytest.fail("decoded a failure"))
    with pytest.raises(RuntimeError, match="restoration"):
        second.collect(station, windows=3)
    doc = json.loads((station / "run.json").read_bytes())
    assert doc["status"] == "failed" and len(doc["attempts"]) == 1
    assert doc["attempts"][0]["outcome"] == "error"
    assert json.loads((station / "budget.json").read_bytes())["closed_utc"]


def test_manual_command_selects_only_qualified_profile(monkeypatch, tmp_path):
    args = {}

    def collect(directory, **kwargs):
        args.update(directory=directory, **kwargs)
        return {"status": "complete"}

    monkeypatch.setattr(second, "collect", collect)
    monkeypatch.setattr(
        sys, "argv", ["scan", "--root", str(tmp_path), "fixed-xyz-1s", str(tmp_path)]
    )
    assert scanner.main() == 0
    assert (args["station"], args["windows"], args["max_attempts"]) == ("development", 1, 2)

    def capture(
        root, station_lock, *, window_ms, second_tunings, max_unpublished, max_analysis_age_s
    ):
        assert root == tmp_path and window_ms == 1000
        assert second_tunings == "current"
        assert max_unpublished is None and max_analysis_age_s is None
        return {"status": "verified"}

    monkeypatch.setattr(scanner, "capture_slot", capture)
    monkeypatch.setattr(
        sys, "argv", ["scan", "--root", str(tmp_path), "capture", "--window-ms", "1000"]
    )
    assert scanner.main() == 0


def test_manual_and_catalog_owner_use_the_same_bound_causal_fleet(tmp_path, monkeypatch):
    digest = "a" * 64
    bracket = dict(
        source_capture_sha256=digest, before_arm_utc_ns=500, after_acquisition_close_utc_ns=655
    )
    second.write_json(tmp_path / "host-utc-bracket.json", bracket)
    second.write_json(tmp_path / "verified.json", {"source_capture_sha256": digest})
    bounds = dict(
        status="available",
        method="causal-starlink-fleet-v1",
        frame="rotating ECEF",
        before_arm_utc_ns=500,
        evaluation_utc_ns=577,
        collected_utc_ns=490,
        catalog_sha256="b" * 64,
        propagated_spacecraft=11040,
        radius_floor_m=6_500_000,
        radius_limit_m=7_500_000,
        speed_floor_mps=7000,
        speed_limit_mps=8500,
        radial_speed_limit_mps=250,
    )
    monkeypatch.setattr(fleet.orbit_feasibility, "fleet_envelope", lambda *args: bounds)
    owner = fleet.read(tmp_path, digest)
    calls = []

    def elevated(args, **kw):
        assert args == ["/usr/bin/sudo", "-n", "-u", "leo", "--", second.FLEET_HELPER]
        assert kw["cwd"] == "/" and kw["env"] == {"PATH": "/usr/bin:/bin"}
        calls.append(json.loads(kw["input"]))
        return SimpleNamespace(stdout=json.dumps(fleet.compute(calls[-1])).encode())

    monkeypatch.setattr(second.subprocess, "run", elevated)
    monkeypatch.setattr(second.os, "access", lambda *args: False)
    assert second.prepare_fleet_context(tmp_path) == owner
    assert second.prepare_fleet_context(tmp_path) == owner  # Sealed context replays offline.
    assert calls == [owner["request"]]
    monkeypatch.setattr(
        fleet.orbit_feasibility, "fleet_envelope", lambda *args: pytest.fail("catalog reopened")
    )
    assert fleet.read(tmp_path, digest) == owner
    assert recovery_report.capture_envelope(tmp_path, {"causal_fleet_context": owner}) == bounds
    with pytest.raises(ValueError, match="different capture"):
        fleet.read(tmp_path, "c" * 64)
    second.write_json(
        tmp_path / "host-utc-bracket.json", {**bracket, "after_acquisition_close_utc_ns": 660}
    )
    with pytest.raises(ValueError, match="another capture or UTC bracket"):
        fleet.read(tmp_path, digest)
    with pytest.raises(ValueError, match="seal"):
        fleet.validate(dict(owner, envelope=dict(bounds, speed_limit_mps=8501)), owner["request"])
    with pytest.raises(ValueError, match="noncausal"):
        fleet.validate(
            fleet.bind(owner["request"], dict(bounds, collected_utc_ns=510)), owner["request"]
        )


@pytest.mark.parametrize(
    "changed",
    [
        {"path": "/tmp"},
        {"before_arm_utc_ns": True},
        {"utc_bracket_sha256": "/var/lib/leo/tle"},
        {"after_acquisition_close_utc_ns": 2**63},
    ],
)
def test_fleet_helper_only_accepts_digests_and_ordered_utc_endpoints(changed):
    request = dict(
        source_capture_sha256="a" * 64,
        utc_bracket_sha256="b" * 64,
        before_arm_utc_ns=300,
        after_acquisition_close_utc_ns=400,
    )
    with pytest.raises(ValueError, match="two ordered"):
        fleet.validate_request(dict(request, **changed))


def test_rf_replay_without_time_or_catalog_has_a_specific_reason(tmp_path, monkeypatch):
    digest = "f" * 64
    second.write_json(tmp_path / "verified.json", {"source_capture_sha256": digest})
    monkeypatch.setattr(second.subprocess, "run", lambda *a, **k: pytest.fail("unexpected sudo"))
    missing = fleet.read(tmp_path, digest)
    assert missing["envelope"]["reason"] == "missing_capture_time_bracket"
    assert second.prepare_fleet_context(tmp_path) == missing
    assert not (tmp_path / fleet.NAME).exists()
    second.write_json(
        tmp_path / "host-utc-bracket.json",
        dict(
            source_capture_sha256=digest, before_arm_utc_ns=500, after_acquisition_close_utc_ns=555
        ),
    )
    monkeypatch.setattr(second.os, "access", lambda *args: True)
    monkeypatch.setattr(
        fleet.orbit_feasibility,
        "fleet_envelope",
        lambda *a: dict(
            status="unavailable",
            reason="catalog_unavailable_or_invalid",
            detail="private archive error",
        ),
    )
    unavailable = second.prepare_fleet_context(tmp_path)
    bounds = recovery_report.capture_envelope(
        tmp_path, {"causal_fleet_context": fleet.read(tmp_path, digest)}
    )
    assert unavailable["envelope"] == bounds
    assert bounds["reason"] == "catalog_unavailable_or_invalid" and "detail" not in bounds

    # Failure in the computation itself must still reach the operator.
    def broken(*args):
        raise TypeError("invalid fleet model")

    monkeypatch.setattr(fleet.orbit_feasibility, "fleet_envelope", broken)
    with pytest.raises(TypeError, match="invalid fleet model"):
        second.prepare_fleet_context(tmp_path)
