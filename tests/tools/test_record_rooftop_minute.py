import errno
import hashlib
import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from tools import record_rooftop_minute as runner


def verified(stage, number, mode="manual"):
    stage.mkdir()
    manifest_data = {
        "window": number,
        "attestation": {"gain_mode": mode, "hardware_gain_db": 30 if mode == "manual" else 42},
        "post_capture_attestation": {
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
        requested_if_hz=runner.trial.roof.MARKER_IF_HZ,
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
            def single(stage, mode):
                prepare()
                calls.append(stage.name)
                handler(stage, len(calls), mode)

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


def test_gain_alternation_persists_across_cycles_and_overflows(tmp_path, scheduled):
    run, _, _ = scheduled
    modes = []

    def once_overflow(stage, number, mode):
        modes.append(mode)
        if number == 2:
            overflow(stage)
        verified(stage, number, mode)

    first = run(once_overflow)["windows"]
    second = run(once_overflow, advance_s=65, boot="reboot")["windows"]
    assert modes == [
        "manual",
        "slow_attack",
        "slow_attack",
        "manual",
        "slow_attack",
        "manual",
        "slow_attack",
    ]
    for row, mode in zip(first + second, ["manual", "slow_attack"] * 3, strict=True):
        assert row["gain_mode"] == row["planned_gain_mode"] == mode
        assert (
            row["manual_gain_db"]
            == row["planned_manual_gain_db"]
            == (30 if mode == "manual" else None)
        )
        assert (row["gain_before_db"], row["gain_after_db"]) == (
            (30, 30) if mode == "manual" else (42, 37)
        )
    assert json.loads((tmp_path / "cadence.json").read_bytes())["next_first_gain_mode"] == "manual"


def test_wrong_gain_mode_never_archives_as_planned(scheduled):
    run, _, _ = scheduled
    result = run(lambda stage, number, mode: verified(stage, number, "manual"))
    assert [w["status"] for w in result["windows"]] == ["verified", "failed", "failed"]
    assert "gain mode disagrees" in result["windows"][1]["detail"]
    assert "gain_mode" not in result["windows"][1]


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
    for field in ("planned_gain_mode", "planned_manual_gain_db"):
        del row[field]
    runner.write_json(runner.state_path(tmp_path, row), row)
    verified(work / "window-02-attempt-01", 100, "manual")
    recovered = run()["windows"]
    assert recovered[1]["status"] == "verified" and recovered[1]["gain_mode"] == "manual"
    assert all(r["planned_gain_mode"] == "manual" for r in recovered)
    assert [r["gain_mode"] for r in run()["windows"]] == ["manual", "slow_attack", "manual"]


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
    assert run(advance_s=13)["status"] == "verified"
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

    def handle(stage, number, mode):
        if number in (1, 3):
            overflow(stage, restored=number == 1)
        verified(stage, number, mode)

    rows = run(handle)["windows"]
    assert [r["status"] for r in rows] == ["verified", "failed", "failed"]
    assert [r["attempts"] for r in rows] == [2, 1, 0]
    assert [r["rejected_overflows"] for r in rows] == [1, 0, 0]
    assert sleeps == [1] and len(calls) == 3
    assert len(list((tmp_path / "recordings").iterdir())) == 1
    assert run()["status"] == "paused"


def test_rejected_overflows_bounded_and_next_window_can_succeed(scheduled):
    run, calls, sleeps = scheduled

    def handle(stage, number, mode):
        if number <= runner.MAX_ATTEMPTS:
            overflow(stage)
        verified(stage, number, mode)

    rows = run(handle)["windows"]
    assert [r["status"] for r in rows] == ["failed", "verified", "verified"]
    assert rows[0]["rejected_overflows"] == runner.MAX_ATTEMPTS
    assert rows[1]["previous_gap_host_bracket_ns"] is None
    assert len(calls) == runner.MAX_ATTEMPTS + 2 and len(sleeps) == runner.MAX_ATTEMPTS - 1


def test_pause_mid_cycle_publishes_completed_window(tmp_path, scheduled):
    run, calls, _ = scheduled

    def handle(stage, number, mode):
        verified(stage, number, mode)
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
