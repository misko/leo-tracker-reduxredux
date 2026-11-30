import errno
import hashlib
import json
from collections import Counter
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import pytest

from tools import record_rooftop_minute as runner


def verified(stage, number, mode="manual", channel=2):
    stage.mkdir()
    nominal = runner.id_if_hz(channel)
    actual = nominal - 3
    manifest_data = {
        "window": number,
        "configuration": {"requested_if_hz": nominal},
        "attestation": {
            "actual_if_hz": actual,
            "gain_mode": mode,
            "hardware_gain_db": 30 if mode == "manual" else 42,
        },
        "post_capture_attestation": {
            "actual_if_hz": actual,
            "gain_mode": mode,
            "hardware_gain_db": 30 if mode == "manual" else 37,
        },
    }
    (stage / "capture.json").write_text(json.dumps(manifest_data))
    manifest = hashlib.sha256((stage / "capture.json").read_bytes()).hexdigest()
    receipt = dict(
        schema="spf.rooftop-continuous-id-verification/v1",
        verified=True,
        serial=runner.trial.roof.SERIAL,
        requested_if_hz=nominal,
        actual_if_hz=actual,
        sample_rate_hz=60_000_000,
        rf_bandwidth_hz=56_000_000,
        gain_mode=mode,
        frames=8,
        acquired_frames=9,
        samples_per_rx=12_000_000,
        iq_bytes=48_000_000,
        whole_capture_iq_bytes=54_000_000,
        payload_counter_interval_bracketed=True,
        sealed_before_download=True,
        consecutive_hardware_counters=True,
        no_observed_overrun=True,
        rx_restored=True,
        source_capture_sha256=manifest,
        first_sample_sequence=number * 1_000_000_000,
        end_sample_sequence=number * 1_000_000_000 + 12_000_000,
    )
    if mode == "manual":
        receipt["manual_gain_db"] = 30
    (stage / "verified.json").write_text(json.dumps(receipt))
    (stage / "host-utc-bracket.json").write_text(
        json.dumps(
            {
                "source_capture_sha256": manifest,
                "before_arm_utc_ns": number * runner.SECOND,
                "after_acquisition_close_utc_ns": number * runner.SECOND + 300_000_000,
            }
        )
    )


def overflow(stage, restored=True):
    stage.mkdir()
    (stage / "capture.json").write_text(
        json.dumps(
            {
                "restoration": {"verified": restored},
                "frames": [],
                "ddr_admission": {"admitted_bytes": 54_000_000},
            }
        )
    )
    raise OSError(errno.EOVERFLOW, "DMA overflow")


@pytest.fixture
def scheduled(tmp_path):
    runner.set_control(tmp_path, True)
    calls = []
    sleeps = []
    utc = 1_800_000_012 * runner.SECOND
    elapsed = 0

    def run(
        handler=verified,
        free=runner.RESERVE * 2,
        *,
        advance_s=0,
        utc_jump_s=0,
        boot="same",
        on_sleep=None,
    ):
        nonlocal elapsed, utc
        elapsed += advance_s * runner.SECOND
        utc += (advance_s + utc_jump_s) * runner.SECOND

        def sleep(seconds):
            nonlocal elapsed, utc
            sleeps.append(seconds)
            elapsed += round(seconds * runner.SECOND)
            utc += round(seconds * runner.SECOND)
            if on_sleep:
                on_sleep()

        @contextmanager
        def backend(work, prepare):
            def single(stage, mode, channel):
                prepare()
                calls.append(stage.name)
                handler(stage, len(calls), mode, channel)

            yield single

        return runner.capture_slot(
            tmp_path,
            tmp_path / "station.lock",
            backend=backend,
            clock=lambda: utc,
            monotonic=lambda: elapsed,
            boot_id=boot,
            sleep=sleep,
            disk_usage=lambda _: SimpleNamespace(free=free),
        )

    return run, calls, sleeps


def test_three_verified_windows_have_gaps(tmp_path, scheduled):
    run, calls, sleeps = scheduled
    result = run()
    assert result["status"] == "verified"
    rows = result["windows"]
    assert [row["window_index"] for row in rows] == [1, 2, 3]
    assert [row["id"][-3:] for row in rows] == ["-01", "-02", "-03"]
    for row in rows:
        assert row["attempts"] == 1 and row["rejected_overflows"] == 0
        assert row["capture_mode"] == "independent"
        assert row["previous_gap_samples"] is None
        published = tmp_path / "recordings" / row["id"]
        assert row["capture_manifest_sha256"] == runner.receipt_digest(published)
    assert [r["previous_gap_host_bracket_ns"] for r in rows] == [
        None,
        [725_000_000, 875_000_000],
        [725_000_000, 875_000_000],
    ]
    assert len(calls) == 3 and sleeps == []


def test_balanced_plan_persists_across_cycles_and_overflows(tmp_path, scheduled, monkeypatch):
    run, _, _ = scheduled
    calls = []
    monkeypatch.setattr(runner.secrets, "token_hex", lambda _: "test-seed")

    def once_overflow(stage, number, mode, channel):
        calls.append((channel, mode))
        if number == 2:
            overflow(stage)
        verified(stage, number, mode, channel)

    rows = run(once_overflow)["windows"]
    for _ in range(7):
        rows += run(once_overflow, advance_s=65, boot="reboot")["windows"]
    pairs = [(r["channel"], r["gain_mode"]) for r in rows]
    assert len(rows) == 24 and calls == [pairs[0], pairs[1], *pairs[1:]]
    for start in (0, 8, 16):
        assert Counter(pairs[start : start + 8]) == Counter(runner.PLAN_PAIRS)
    assert pairs[:8] != pairs[8:16]
    for i, row in enumerate(rows):
        channel, mode = runner.assignment("test-seed", i)
        assert row["plan_id"] == "test-seed" and row["plan_ordinal"] == i
        assert row["plan_start_utc_ns"] == rows[0]["scheduled_utc_ns"]
        assert row["channel"] == row["planned_channel"] == channel
        assert row["requested_if_hz"] == row["planned_if_hz"] == runner.id_if_hz(channel)
        assert row["actual_if_hz"] == row["planned_if_hz"] - 3
        assert row["gain_mode"] == row["planned_gain_mode"] == mode
        assert (
            row["manual_gain_db"]
            == row["planned_manual_gain_db"]
            == (30 if mode == "manual" else None)
        )
        assert (row["gain_before_db"], row["gain_after_db"]) == (
            (30, 30) if mode == "manual" else (42, 37)
        )
    assert json.loads((tmp_path / "cadence.json").read_bytes())["next_ordinal"] == 24


def test_wrong_gain_mode_never_archives_as_planned(scheduled):
    run, _, _ = scheduled
    result = run(
        lambda stage, number, mode, channel: verified(
            stage, number, runner.NEXT_GAIN_MODE[mode] if number == 2 else mode, channel
        )
    )
    assert [w["status"] for w in result["windows"]] == ["verified", "failed", "failed"]
    assert "gain mode disagrees" in result["windows"][1]["detail"]
    assert "gain_mode" not in result["windows"][1]


def test_actual_channel_must_match_plan(scheduled):
    run, _, _ = scheduled
    result = run(lambda stage, number, mode, ch: verified(stage, number, mode, ch % 4 + 1))
    assert [r["status"] for r in result["windows"]] == ["failed"] * 3
    assert "verified IF disagrees" in result["windows"][0]["detail"]
    assert all("actual_if_hz" not in r for r in result["windows"])


def test_pre_and_post_lo_readbacks_must_match_receipt(tmp_path):
    stage = tmp_path / "stage"
    verified(stage, 0, "slow_attack", 4)
    path = stage / "verified.json"
    receipt = json.loads(path.read_text())
    receipt["actual_if_hz"] += 1
    path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="readback"):
        runner.receipt_digest(stage)


def test_backend_requests_per_window_lo_and_gain(tmp_path, monkeypatch):
    verifier_path = tmp_path / "mock_verifier.py"
    verifier_path.write_bytes(b"mock verifier")
    monkeypatch.setitem(
        runner.trial.roof.CHANNEL_EXTENDED_SHA256,
        "verify",
        hashlib.sha256(verifier_path.read_bytes()).hexdigest(),
    )
    verifier = SimpleNamespace(__file__=verifier_path, verify_capture=lambda _: {})
    bench = SimpleNamespace(
        initialize=lambda path, **_: path.write_text("{}"),
        ledger_lock=lambda _: nullcontext(),
        save=runner.write_json,
        utc=lambda: "now",
    )
    calls = []

    def record(path, **options):
        path.mkdir()
        calls.append(options)
        return {"source_capture_sha256": "mock"}

    radio = SimpleNamespace(_capture_reference=record)
    monkeypatch.setattr(runner.trial.roof, "rooftop_release", lambda: (bench, verifier, radio))
    with runner.open_backend(tmp_path, lambda: None) as single:
        for ch, mode in runner.PLAN_PAIRS:
            single(tmp_path / f"{ch}-{mode}", mode, ch)
    assert len(calls) == 8
    for call, (ch, mode) in zip(calls, runner.PLAN_PAIRS, strict=True):
        assert call["reference_lo_hz"] == runner.id_if_hz(ch)
        assert call["dwell_ms"] == 200 and call["rate"] == 60_000_000
        assert call["bandwidth"] == 56_000_000 and call["gain_mode"] == mode
        assert call.get("gain_db") == (30 if mode == "manual" else None)


def test_skipped_cycle_consumes_its_three_assignments(scheduled):
    run, _, _ = scheduled
    skipped = run(free=runner.RESERVE)["windows"]
    completed = run()["windows"]
    assert [r["plan_ordinal"] for r in skipped + completed] == list(range(6))
    assert all(r["plan_id"] == skipped[0]["plan_id"] for r in completed)
    assert all(r["status"] == "skipped" and "channel" not in r for r in skipped)
    assert all(r["status"] == "verified" for r in completed)


def test_recover_legacy_manual_handoff_and_then_start_new_gain_plan(tmp_path, scheduled):
    run, _, _ = scheduled
    previous = 1_800_000_000 * runner.SECOND
    row = runner.window_rows(previous, None)[1]
    work = tmp_path / "attempts" / row["cycle_id"]
    work.mkdir(parents=True)
    (tmp_path / "states").mkdir()
    (tmp_path / "recordings").mkdir()
    runner.write_json(tmp_path / ".inflight.json", {"scheduled_utc_ns": previous})
    row.update(status="capturing", attempts=1)
    for field in (
        "planned_gain_mode",
        "planned_manual_gain_db",
        "planned_channel",
        "planned_if_hz",
    ):
        del row[field]
    runner.write_json(runner.state_path(tmp_path, row), row)
    verified(work / "window-02-attempt-01", 100, "manual")
    recovered = run()["windows"]
    assert recovered[1]["status"] == "verified" and recovered[1]["gain_mode"] == "manual"
    assert all(r["planned_gain_mode"] == "manual" for r in recovered)
    assert "plan_id" not in recovered[1] and recovered[1]["channel"] == 2
    new = run()["windows"]
    assert [r["plan_ordinal"] for r in new] == [0, 1, 2]
    assert all(r["status"] == "verified" for r in new)


def test_reload_waits_only_remaining_time_despite_wall_clock_jump(tmp_path, scheduled):
    run, calls, sleeps = scheduled
    first = run()
    second = run(advance_s=7, utc_jump_s=90)
    assert first["cycle_id"] != second["cycle_id"]
    assert second["status"] == "verified" and len(calls) == 6
    assert sum(sleeps) == 53
    assert json.loads((tmp_path / "cadence.json").read_bytes())["cycle_id"] == second["cycle_id"]


def test_migration_of_existing_triplet_and_reboot_fall_back_to_utc(tmp_path, scheduled):
    run, calls, sleeps = scheduled
    first = run()
    cadence = tmp_path / "cadence.json"
    finished = json.loads(cadence.read_bytes())["finished_utc_ns"]
    cadence.unlink()
    for row in first["windows"]:
        row["updated_utc_ns"] = finished
        runner.write_json(runner.state_path(tmp_path, row), row)
    second = run(advance_s=13)
    assert second["status"] == "verified"
    assert second["windows"][0]["plan_id"] == first["windows"][0]["plan_id"]
    assert second["windows"][0]["plan_ordinal"] == 3
    assert sum(sleeps) == 47
    sleeps.clear()
    assert run(advance_s=9, boot="other")["status"] == "verified"
    assert sum(sleeps) == 51 and len(calls) == 9


def test_pause_during_early_activation_ends_without_acquisition(tmp_path, scheduled):
    run, calls, sleeps = scheduled
    run()
    assert run(on_sleep=lambda: runner.set_control(tmp_path, False)) == {"status": "paused"}
    assert sleeps == [1] and len(calls) == 3


def test_overflow_recovers_but_unsafe_restoration_stops_remaining(tmp_path, scheduled):
    run, calls, sleeps = scheduled

    def handle(stage, number, mode, channel):
        if number in (1, 3):
            overflow(stage, restored=number == 1)
        verified(stage, number, mode, channel)

    rows = run(handle)["windows"]
    assert [r["status"] for r in rows] == ["verified", "failed", "failed"]
    assert [r["attempts"] for r in rows] == [2, 1, 0]
    assert [r["rejected_overflows"] for r in rows] == [1, 0, 0]
    assert sleeps == [1] and len(calls) == 3
    assert len(list((tmp_path / "recordings").iterdir())) == 1
    assert run()["status"] == "paused"


def test_rejected_overflows_bounded_and_next_window_can_succeed(scheduled):
    run, calls, sleeps = scheduled

    def handle(stage, number, mode, channel):
        if number <= runner.MAX_ATTEMPTS:
            overflow(stage)
        verified(stage, number, mode, channel)

    rows = run(handle)["windows"]
    assert [r["status"] for r in rows] == ["failed", "verified", "verified"]
    assert rows[0]["rejected_overflows"] == runner.MAX_ATTEMPTS
    assert rows[1]["previous_gap_host_bracket_ns"] is None
    assert len(calls) == runner.MAX_ATTEMPTS + 2 and len(sleeps) == runner.MAX_ATTEMPTS - 1


def test_pause_mid_cycle_publishes_completed_window(tmp_path, scheduled):
    run, calls, _ = scheduled

    def handle(stage, number, mode, channel):
        verified(stage, number, mode, channel)
        runner.set_control(tmp_path, False)

    rows = run(handle)["windows"]
    assert [r["status"] for r in rows] == ["verified", "skipped", "skipped"]
    assert len(calls) == 1 and run()["status"] == "paused"


@pytest.mark.parametrize("reason", ["space", "station-lock"])
def test_resource_contention_leaves_receipts_without_opening_receiver(tmp_path, scheduled, reason):
    run, calls, _ = scheduled
    if reason == "space":
        result = run(free=runner.RESERVE)
    else:
        with runner.lock(tmp_path / "station.lock", wait=False):
            result = run()
    assert result["status"] == "skipped"
    assert len(result["windows"]) == 3
    assert calls == []


def test_handoff_restart_after_first_rename_never_recaptures(tmp_path, scheduled, monkeypatch):
    run, calls, _ = scheduled
    original = runner.publish_directory
    count = 0

    def interrupted(stage, target):
        nonlocal count
        original(stage, target)
        count += 1
        if count == 1:
            raise KeyboardInterrupt()

    monkeypatch.setattr(runner, "publish_directory", interrupted)
    with pytest.raises(KeyboardInterrupt):
        run()
    assert (tmp_path / ".inflight.json").exists()
    assert run()["status"] == "verified"
    assert len(calls) == 3 and count == 3
    assert not (tmp_path / ".inflight.json").exists()


def test_control_defaults_and_expiration(tmp_path):
    assert not runner.enabled(tmp_path, 0)
    control = runner.set_control(tmp_path, True, minutes=1)
    assert runner.enabled(tmp_path, control["updated_utc_ns"])
    assert not runner.enabled(tmp_path, control["expires_utc_ns"])
    assert runner.set_control(tmp_path, True)["expires_utc_ns"] is None
    with pytest.raises(ValueError):
        runner.set_control(tmp_path, True, minutes=0)
