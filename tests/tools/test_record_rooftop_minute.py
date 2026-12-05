import errno
import hashlib
import json
import sys
from collections import Counter
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import pytest

from tools import record_rooftop_minute as runner


def verified(
    stage,
    number,
    mode="manual",
    channel=2,
    window_ms=200,
    *,
    requested_if_hz=None,
    rf_bandwidth_hz=56_000_000,
):
    stage.mkdir()
    nominal = runner.XYZ_IF_HZ if window_ms == 1000 else runner.id_if_hz(channel)
    nominal = nominal if requested_if_hz is None else requested_if_hz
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
    if window_ms == 400:
        manifest_data["schema"] = "spf.fixed-burst-profile-capture/v1"
        manifest_data["configuration"].update(
            window_ms=400,
            refill_us=25_000,
            requested_dma_buffers=8,
            samples_per_frame=1_500_000,
            manual_gain_db=30,
        )
    elif window_ms == 1000:
        for key in ("attestation", "post_capture_attestation"):
            manifest_data[key]["rf_bandwidth_hz"] = rf_bandwidth_hz
        manifest_data.update(
            schema=runner.DIRECT_CAPTURE_SCHEMA,
            configuration=dict(
                runner.direct_proof.PROFILE,
                requested_if_hz=nominal,
                rf_bandwidth_hz=rf_bandwidth_hz,
                serial=runner.trial.roof.SERIAL,
                uri=f"ip:{runner.trial.roof.HOST}",
            ),
            restoration={"verified": True},
            context_closed_monotonic_ns=1,
        )
    (stage / "capture.json").write_text(json.dumps(manifest_data))
    manifest = hashlib.sha256((stage / "capture.json").read_bytes()).hexdigest()
    receipt = dict(
        schema="spf.rooftop-continuous-id-verification/v1",
        verified=True,
        serial=runner.trial.roof.SERIAL,
        requested_if_hz=nominal,
        actual_if_hz=actual,
        sample_rate_hz=60_000_000,
        rf_bandwidth_hz=rf_bandwidth_hz,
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
    if mode == "manual" and window_ms == 200:
        receipt["manual_gain_db"] = 30
    if window_ms == 400:
        receipt.update(
            schema="spf.fixed-burst-profile-verification/v1",
            frames=16,
            acquired_frames=17,
            configuration=manifest_data["configuration"],
            requested_dma_buffers=8,
            samples_per_rx=24_000_000,
            iq_bytes=96_000_000,
            whole_capture_iq_bytes=102_000_000,
            end_sample_sequence=receipt["first_sample_sequence"] + 24_000_000,
            witness={"first_sample_sequence": receipt["first_sample_sequence"] + 24_000_000},
        )
    elif window_ms == 1000:
        for legacy_key in (
            "whole_capture_iq_bytes",
            "payload_counter_interval_bracketed",
            "sealed_before_download",
            "consecutive_hardware_counters",
            "no_observed_overrun",
            "rx_restored",
        ):
            del receipt[legacy_key]
        end = receipt["first_sample_sequence"] + 60_000_000
        receipt.update(
            schema=runner.direct_proof.SCHEMA,
            configuration=manifest_data["configuration"],
            uri=f"ip:{runner.trial.roof.HOST}",
            hardware_gain_db=30,
            missing_samples=0,
            gap_boundaries=0,
            frames=40,
            acquired_frames=41,
            samples_per_rx=60_000_000,
            iq_bytes=240_000_000,
            end_sample_sequence=end,
            witness={"first_sample_sequence": end, "iq_bytes": 6_000_000},
        )
    (stage / "verified.json").write_text(json.dumps(receipt))
    (stage / "host-utc-bracket.json").write_text(
        json.dumps(
            {
                "source_capture_sha256": manifest,
                "before_arm_utc_ns": number * runner.SECOND,
                "after_acquisition_close_utc_ns": number * runner.SECOND
                + (window_ms + 100) * 1_000_000,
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
        window_ms=200,
        second_tunings="current",
        start_period_s=None,
        capture_time_s=0,
        max_unpublished=None,
        max_analysis_age_s=None,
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
            def single(stage, mode, channel, **tuning):
                nonlocal elapsed, utc
                prepare()
                calls.append(stage.name)
                if second_tunings in ("balanced", "balanced-three"):
                    handler(stage, len(calls), mode, channel, **tuning)
                else:
                    handler(stage, len(calls), mode, channel)
                elapsed += capture_time_s * runner.SECOND
                utc += capture_time_s * runner.SECOND

            yield single

        return runner.capture_slot(
            tmp_path,
            tmp_path / "station.lock",
            backend=backend,
            window_ms=window_ms,
            second_tunings=second_tunings,
            start_period_s=start_period_s,
            max_unpublished=max_unpublished,
            max_analysis_age_s=max_analysis_age_s,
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


def test_400ms_triplet_requires_correct_receipt_and_uses_400ms_gap_bounds(tmp_path, scheduled):
    run, calls, sleeps = scheduled

    def record(stage, number, mode, channel):
        verified(stage, number, mode, channel, window_ms=400)

    rows = run(record, window_ms=400)["windows"]
    assert len(calls) == 3 and not sleeps
    for row in rows:
        assert row["status"] == "verified" and row["planned_window_ms"] == row["window_ms"] == 400
        assert row["science_bytes"] == 96_000_000 and row["whole_capture_iq_bytes"] == 102_000_000
        assert row["science_samples"] == 24_000_000
        assert row["requested_if_hz"] == runner.id_if_hz(row["planned_channel"])
    assert rows[1]["previous_gap_host_bracket_ns"] == [525_000_000, 675_000_000]
    assert rows[2]["previous_gap_host_bracket_ns"] == rows[1]["previous_gap_host_bracket_ns"]
    saved = tmp_path / "recordings" / rows[0]["id"]
    with pytest.raises(ValueError, match="length"):
        runner.read_verified(saved, rows[0]["gain_mode"], planned_window_ms=200)
    receipt = json.loads((saved / "verified.json").read_bytes())
    receipt["witness"]["first_sample_sequence"] -= 1
    runner.write_json(saved / "verified.json", receipt)
    with pytest.raises(ValueError, match="witness"):
        runner.receipt_digest(saved)


def test_400ms_rejects_legacy_capture(scheduled):
    run, _, _ = scheduled
    rows = run(window_ms=400)["windows"]
    assert all(r["status"] == "failed" for r in rows)
    assert "length" in rows[0]["detail"]


def test_fixed_xyz_triplet_and_switch_back_to_legacy_plan(tmp_path, scheduled):
    run, _, _ = scheduled
    previous = run()["windows"]

    def record(stage, number, mode, channel):
        assert (mode, channel) == ("manual", 2)
        verified(stage, number * 2, mode, channel, window_ms=1000)

    rows = run(record, window_ms=1000)["windows"]
    assert [(r["status"], r["attempts"]) for r in rows] == [("verified", 1)] * 3
    for row in rows:
        assert row["planned_tuning"] == row["tuning"] == "xyz"
        assert row["planned_channel"] == row["channel"] == 2
        assert row["planned_if_hz"] == row["requested_if_hz"] == 1_342_343_750
        assert row["actual_if_hz"] == row["requested_if_hz"] - 3
        assert row["planned_window_ms"] == row["window_ms"] == 1000
        assert (row["science_bytes"], row["whole_capture_iq_bytes"]) == (240_000_000, 246_000_000)
        assert row["channel_selection"] == runner.FIXED_XYZ
    assert rows[0]["previous_gap_host_bracket_ns"] is None
    assert (
        rows[1]["previous_gap_host_bracket_ns"]
        == rows[2]["previous_gap_host_bracket_ns"]
        == [
            925_000_000,
            1_075_000_000,
        ]
    )
    following = run()["windows"]
    assert [r["plan_ordinal"] for r in previous + rows + following] == list(range(9))
    assert all(r["channel_selection"] == runner.UNIFORM_CHANNEL for r in following)
    stage = tmp_path / "recordings" / rows[0]["id"]
    receipt = json.loads((stage / "verified.json").read_bytes())
    receipt["witness"]["first_sample_sequence"] += 1
    runner.write_json(stage / "verified.json", receipt)
    with pytest.raises(ValueError, match="witness"):
        runner.receipt_digest(stage)


def test_direct_expiry_skips_even_before_ledger_reservation(scheduled, tmp_path):
    run, calls, _ = scheduled
    now = 1_800_000_012 * runner.SECOND
    runner.write_json(
        tmp_path / "control.json",
        dict(
            schema_version=1,
            enabled=True,
            updated_utc_ns=now,
            expires_utc_ns=now + (runner.GUARD_SECONDS - 1) * runner.SECOND,
        ),
    )
    rows = run(window_ms=1000)["windows"]
    assert not calls
    assert all(r["status"] == "skipped" and r["attempts"] == 0 for r in rows)


def test_balanced_second_tunings_survive_triplets_and_reject_a_swapped_receipt(tmp_path, scheduled):
    run, _, _ = scheduled

    def record(stage, number, mode, channel, **profile):
        verified(stage, number * 2, mode, channel, 1000, **profile)

    options = dict(window_ms=1000, second_tunings="balanced")
    rows = run(record, **options)["windows"] + run(record, **options)["windows"]
    centers = [row["planned_if_hz"] for row in rows]
    assert set(centers[:2]) == {runner.XYZ_IF_HZ, runner.DIRECT_XYZ_IF_HZ}
    assert centers == centers[:2] * 3
    for row in rows:
        assert row["status"] == "verified" and row["channel_selection"] == runner.PAIRED_XYZ
        assert row["requested_if_hz"] == row["planned_if_hz"]
        assert (
            row["tuning"]
            == row["planned_tuning"]
            == runner.second_xyz_tuning(row["requested_if_hz"])
        )
        saved = tmp_path / "recordings" / row["id"]
        other = next(c for c in centers if c != row["planned_if_hz"])
        with pytest.raises(ValueError, match="scheduled"):
            runner.read_verified(saved, "manual", 2, 1000, planned_if_hz=other)
    with pytest.raises(ValueError, match="only for one-second"):
        run(window_ms=400, second_tunings="balanced")


def test_three_profiles_per_triplet_rotate_through_all_slots_and_verify_bandwidth(
    tmp_path, scheduled
):
    run, _, _ = scheduled

    def record(stage, number, mode, channel, **profile):
        verified(stage, number * 2, mode, channel, 1000, **profile)

    # Existing plans retain their ordinal and their historical IF-only assignments.
    prior = run(record, window_ms=1000, second_tunings="balanced")["windows"]
    runs = [
        run(record, window_ms=1000, second_tunings="balanced-three")["windows"] for _ in range(3)
    ]
    expected = {
        "xyz": (1_342_343_750, 56_000_000),
        "xyz_direct": (1_341_810_378, 56_000_000),
        "xyz_direct_49_68": (1_341_810_378, 49_680_000),
    }
    assert sorted(r["plan_ordinal"] for run_rows in runs for r in run_rows) == list(range(3, 12))
    for run_rows in runs:
        assert {r["tuning"] for r in run_rows} == set(expected)
        for row in run_rows:
            assert row["plan_id"] == prior[0]["plan_id"]
            assert row["status"] == "verified" and row["channel_selection"] == runner.TRIPLET_XYZ
            assert row["tuning"] == row["planned_tuning"]
            assert (row["requested_if_hz"], row["rf_bandwidth_hz"]) == expected[row["tuning"]]
            assert row["rf_bandwidth_hz"] == row["planned_rf_bandwidth_hz"]
            if row["requested_if_hz"] == runner.DIRECT_XYZ_IF_HZ:
                wrong_width = next(
                    bw
                    for center, bw in expected.values()
                    if center == row["requested_if_hz"] and bw != row["rf_bandwidth_hz"]
                )
                with pytest.raises(ValueError, match="RF bandwidth.*scheduled"):
                    runner.read_verified(
                        tmp_path / "recordings" / row["id"],
                        "manual",
                        2,
                        1000,
                        planned_if_hz=row["requested_if_hz"],
                        planned_rf_bandwidth_hz=wrong_width,
                    )
    for slot in zip(*runs, strict=True):
        assert {r["tuning"] for r in slot} == set(expected)
    with pytest.raises(ValueError, match="only for one-second"):
        run(window_ms=400, second_tunings="balanced-three")


def test_direct_late_native_gate_preserves_zero_attempt_count(scheduled):
    run, _, _ = scheduled

    def expired(stage, *_):
        stage.mkdir()
        runner.write_json(
            stage / "capture.json",
            dict(
                schema=runner.DIRECT_CAPTURE_SCHEMA,
                failure_stage="station-lease",
                restoration=None,
            ),
        )
        raise runner.SchedulePaused("expired before arm")

    rows = run(expired, window_ms=1000)["windows"]
    assert all(r["status"] == "skipped" and r["attempts"] == 0 for r in rows)


def test_direct_verified_retry_is_counted_separately(tmp_path, scheduled):
    from tools.rooftop_profile400 import RestoredOverflow

    run, calls, sleeps = scheduled

    def record(stage, number, mode, channel):
        if number == 1:
            stage.mkdir()
            runner.write_json(stage / "capture.json", {"restoration": {"verified": True}})
            raise RestoredOverflow(errno.EOVERFLOW, "restored direct overflow")
        verified(stage, number * 2, mode, channel, window_ms=1000)

    rows = run(record, window_ms=1000)["windows"]
    assert all(r["status"] == "verified" for r in rows)
    assert [r["attempts"] for r in rows] == [2, 1, 1]
    assert [r["rejected_overflows"] for r in rows] == [1, 0, 0]
    assert sleeps == [1] and len(calls) == 4
    assert (tmp_path / "attempts" / rows[0]["cycle_id"] / calls[0] / "capture.json").exists()


def test_direct_backend_routes_only_to_bound_native_recorder(tmp_path, monkeypatch):
    from tools import fixed_xyz_second as second

    bench = SimpleNamespace(
        initialize=lambda path, *, check_automation: runner.write_json(path, {"attempts": []}),
        ledger_lock=lambda _: nullcontext(),
        save=runner.write_json,
        utc=lambda: "now",
    )
    radio = object()
    ledger = tmp_path / "budget.json"

    def load(host_tools, station):
        assert (host_tools, station) == (second.DIRECT_TOOLS, "rooftop")
        return bench, None, radio, None

    def record(
        stage,
        actual_ledger,
        bound_bench,
        bound_radio,
        guard,
        *,
        mode,
        channel,
        requested_if_hz,
        rf_bandwidth_hz,
    ):
        assert requested_if_hz == runner.DIRECT_XYZ_IF_HZ
        assert rf_bandwidth_hz == runner.TIGHT_XYZ_RF_BANDWIDTH_HZ
        assert (stage, actual_ledger, bound_bench, bound_radio, mode, channel) == (
            tmp_path / "stage",
            ledger,
            bench,
            radio,
            "manual",
            2,
        )
        with guard(ledger, seconds=runner.GUARD_SECONDS):
            return "verified"

    def reserve(doc, seconds, *_):
        doc["attempts"].append({"seconds": seconds})
        return doc["attempts"][-1]

    monkeypatch.setattr(second, "load_station", load)
    monkeypatch.setattr(second, "record_scheduled", record)
    bench.reserve = reserve
    with runner.open_backend(tmp_path, lambda: None, window_ms=1000) as capture:
        assert (
            capture(
                tmp_path / "stage",
                "manual",
                2,
                requested_if_hz=runner.DIRECT_XYZ_IF_HZ,
                rf_bandwidth_hz=runner.TIGHT_XYZ_RF_BANDWIDTH_HZ,
            )
            == "verified"
        )
    budget = json.loads(ledger.read_bytes())
    assert budget["closed_utc"] == "now"
    assert budget["attempts"][0]["seconds"] == runner.GUARD_SECONDS
    assert budget["attempts"][0]["outcome"] == "complete"


def test_direct_restoration_failure_without_proof_pauses(scheduled, tmp_path):
    run, _, _ = scheduled

    def fail(stage, *_):
        stage.mkdir()
        runner.write_json(
            stage / "capture.json",
            dict(
                schema=runner.DIRECT_CAPTURE_SCHEMA,
                before={"gain": 30},
                failure_stage="restore",
                restoration=None,
                context_closed_monotonic_ns=1,
            ),
        )
        raise RuntimeError("radio restoration failed")

    rows = run(fail, window_ms=1000)["windows"]
    assert [r["attempts"] for r in rows] == [1, 0, 0]
    assert all(r["status"] == "failed" for r in rows)
    assert not runner.read_control(tmp_path)["enabled"]


def test_uniform_draw_persists_across_cycles_and_overflows(tmp_path, scheduled, monkeypatch):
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
    for start in range(0, len(pairs), 2):
        assert {mode for _, mode in pairs[start : start + 2]} == {"manual", "slow_attack"}
    assert any(pairs[i][0] == pairs[i - 1][0] for i in range(1, len(pairs)))
    for i, row in enumerate(rows):
        assert row["channel_selection"] == runner.UNIFORM_CHANNEL
        channel, mode = runner.assignment("test-seed", i, runner.UNIFORM_CHANNEL)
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


def test_uniform_channel_distribution_and_legacy_plan_recovery():
    counts = Counter(
        runner.assignment("distribution-test", i, runner.UNIFORM_CHANNEL) for i in range(32_768)
    )
    assert set(counts) == set(runner.PLAN_PAIRS)
    assert all(3800 < n < 4400 for n in counts.values())
    old = {"plan_id": "legacy", "first_ordinal": 6, "plan_start_utc_ns": 1}
    rows = runner.window_rows(1, plan=old)
    assert [(r["planned_channel"], r["planned_gain_mode"]) for r in rows] == [
        runner.assignment("legacy", i) for i in range(6, 9)
    ]
    assert Counter(runner.assignment("legacy", i) for i in range(8)) == Counter(runner.PLAN_PAIRS)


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
    with runner.open_backend(tmp_path, lambda: None, window_ms=200) as single:
        for ch, mode in runner.PLAN_PAIRS:
            single(tmp_path / f"{ch}-{mode}", mode, ch)
    assert len(calls) == 8
    for call, (ch, mode) in zip(calls, runner.PLAN_PAIRS, strict=True):
        assert call["reference_lo_hz"] == runner.id_if_hz(ch)
        assert call["dwell_ms"] == 200 and call["rate"] == 60_000_000
        assert call["bandwidth"] == 56_000_000 and call["gain_mode"] == mode
        assert call.get("gain_db") == (30 if mode == "manual" else None)


def test_default_backend_reserves_native_profile_and_closes_ledger(tmp_path, monkeypatch):
    from tools import rooftop_profile400 as profile

    calls = []
    ledger = tmp_path / "budget.json"
    monkeypatch.setitem(
        sys.modules,
        "pluto_plus.hardware.preflight",
        SimpleNamespace(verify_metadata_runtime=lambda abi: calls.append(("abi", abi))),
    )

    def reserve(doc, seconds, *_):
        assert seconds == 0.425
        doc["attempts"].append({})
        return doc["attempts"][-1]

    bench = SimpleNamespace(
        initialize=lambda path, *, check_automation: runner.write_json(path, {"attempts": []}),
        ledger_lock=lambda _: nullcontext(),
        save=runner.write_json,
        reserve=reserve,
        utc=lambda: "now",
    )

    def capture(stage, setting, *, budget_ledger, prior_50_pass, guard_factory):
        assert budget_ledger == ledger
        assert json.loads(prior_50_pass.read_bytes()) == {"prior_verified": True}
        with guard_factory(budget_ledger, seconds=0.425):
            calls.append(("arm", setting))
            stage.mkdir()
        return {"source_capture_sha256": "fixture"}

    api = SimpleNamespace(capture_burst=capture)
    monkeypatch.setattr(
        profile,
        "load_tools",
        lambda _: (
            bench,
            SimpleNamespace(verify_capture=lambda _: {"prior_verified": True}),
            None,
            api,
            None,
        ),
    )
    monkeypatch.setattr(
        profile, "qualified_profile", lambda module, requested, mode: (requested, mode)
    )
    with runner.open_backend(tmp_path, lambda: calls.append("prepare")) as record:
        for ch, mode in runner.PLAN_PAIRS:
            record(tmp_path / f"ch{ch}-{mode}", mode, ch)
    assert calls[0] == ("abi", 3)
    for idx, (ch, mode) in enumerate(runner.PLAN_PAIRS):
        assert calls[2 * idx + 1 : 2 * idx + 3] == ["prepare", ("arm", (runner.id_if_hz(ch), mode))]
        bracket = json.loads((tmp_path / f"ch{ch}-{mode}" / "host-utc-bracket.json").read_bytes())
        assert bracket["source_capture_sha256"] == "fixture"
        assert bracket["before_arm_utc_ns"] < bracket["after_acquisition_close_utc_ns"]
    budget = json.loads(ledger.read_bytes())
    assert budget["closed_utc"] == "now" and len(budget["attempts"]) == 8
    assert all(a["outcome"] == "complete" for a in budget["attempts"])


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


def test_start_period_counts_capture_time_and_keeps_existing_deadline(tmp_path, scheduled):
    run, _, sleeps = scheduled
    run()
    prior = runner.read_cadence(tmp_path)
    first = run(start_period_s=45, capture_time_s=10)
    start = first["windows"][0]["scheduled_utc_ns"]
    assert start == prior["next_eligible_utc_ns"]
    assert sum(sleeps) == 60
    cadence = runner.read_cadence(tmp_path)
    assert cadence["clock_source"] == "capture_start" and cadence["start_period_s"] == 45
    assert cadence["finished_utc_ns"] == start + 30 * runner.SECOND
    assert cadence["next_eligible_utc_ns"] == start + 45 * runner.SECOND
    sleeps.clear()
    second = run(start_period_s=45, advance_s=5, utc_jump_s=90)
    assert sum(sleeps) == 10
    assert second["windows"][0]["scheduled_utc_ns"] == start + 135 * runner.SECOND


def test_overrun_starts_one_new_triplet_and_resets_floor(tmp_path, scheduled):
    run, _, sleeps = scheduled
    first = run(start_period_s=45, capture_time_s=23)
    start = first["windows"][0]["scheduled_utc_ns"]
    assert runner.read_cadence(tmp_path)["next_eligible_utc_ns"] == start + 69 * runner.SECOND
    second = run(start_period_s=45)
    assert not sleeps
    assert second["windows"][0]["scheduled_utc_ns"] == start + 69 * runner.SECOND
    third = run(start_period_s=45)
    assert sum(sleeps) == 45
    assert third["windows"][0]["scheduled_utc_ns"] == start + 114 * runner.SECOND


@pytest.mark.parametrize(("boot", "wait"), [("same", 30), ("other", 20)])
def test_start_period_survives_interrupted_seal_and_clock_changes(
    tmp_path, scheduled, monkeypatch, boot, wait
):
    run, calls, sleeps = scheduled
    with monkeypatch.context() as patch:

        def interrupt(stage, target):
            raise KeyboardInterrupt()

        patch.setattr(runner, "publish_directory", interrupt)
        with pytest.raises(KeyboardInterrupt):
            run(start_period_s=45, capture_time_s=4)
    # Recovery may run under different settings. Honor the interrupted plan.
    assert run(boot=boot, advance_s=3, utc_jump_s=10)["status"] == "verified"
    assert len(calls) == 3
    cadence = runner.read_cadence(tmp_path)
    assert cadence["next_eligible_utc_ns"] - cadence["finished_utc_ns"] == wait * runner.SECOND
    assert run(boot="another", start_period_s=45)["status"] == "verified"
    assert sum(sleeps) == wait and len(calls) == 6


@pytest.mark.parametrize("invalid", [0, -1, 1.5, True])
def test_start_period_rejects_invalid_values(scheduled, invalid):
    run, calls, _ = scheduled
    with pytest.raises(ValueError, match="start-period-s"):
        run(start_period_s=invalid)
    assert not calls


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


def test_queue_reserves_whole_triplet_and_resumes_without_phantom_slots(tmp_path, scheduled):
    run, calls, _ = scheduled
    first = run(max_unpublished=6)
    second = run(max_unpublished=6)
    assert first["status"] == second["status"] == "verified"
    cadence = (tmp_path / "cadence.json").read_bytes()
    states = sorted((tmp_path / "states").iterdir())
    attempts = sorted((tmp_path / "attempts").iterdir())
    work = tmp_path / "work"
    work.mkdir()
    ids = [r["id"] for r in first["windows"]]
    runner.write_json(work / f"{ids[0]}.json", dict(status="analyzing"))
    runner.write_json(
        work / f"{ids[1]}.json",
        dict(
            status="analysis_failed",
            retry_after_s=first["windows"][0]["scheduled_utc_ns"] / 1e9 + 200,
        ),
    )
    runner.write_json(work / f"{ids[2]}.json", dict(status="analysis_failed", retry_after_s=0))
    for _ in range(2):
        held = run(max_unpublished=6, max_analysis_age_s=300)
        assert held["status"] == "deferred"
        assert held["reasons"] == ["insufficient_analysis_capacity"]
        counts = ("unpublished", "pending", "analyzing", "retry_delayed", "retry_ready")
        assert [held[k] for k in counts] == [6, 3, 1, 1, 1]
        assert held["oldest_recording"] == ids[0] and held["oldest_scheduled_age_s"] == 120
        assert held == json.loads((tmp_path / "pacing.json").read_bytes())
    assert len(calls) == 6 and not (tmp_path / ".inflight.json").exists()
    assert sorted((tmp_path / "states").iterdir()) == states
    assert sorted((tmp_path / "attempts").iterdir()) == attempts
    assert (tmp_path / "cadence.json").read_bytes() == cadence
    assert runner.read_control(tmp_path)["enabled"]
    for name in ids:
        (tmp_path / "reports" / name).mkdir(parents=True)
    released = run(max_unpublished=6, max_analysis_age_s=300)
    assert released["status"] == "verified" and released["windows"][0]["plan_ordinal"] == 6
    assert json.loads((tmp_path / "pacing.json").read_bytes())["status"] == "admitted"


def test_queue_checks_after_cadence_and_holds_overdue_legacy_recording(tmp_path, scheduled):
    run, calls, _ = scheduled
    first = run()
    for row in first["windows"]:
        (tmp_path / "reports" / row["id"]).mkdir(parents=True)
    # The publisher also handles earlier records without the triplet suffix.
    before = first["windows"][0]["scheduled_utc_ns"] - 240 * runner.SECOND
    legacy = runner.slot_id(before)
    archived = tmp_path / "recordings" / legacy
    late = run(
        max_unpublished=6,
        max_analysis_age_s=300,
        on_sleep=lambda: archived.mkdir(exist_ok=True),
    )
    assert late["status"] == "deferred" and late["unpublished"] == 1
    assert late["reasons"] == ["oldest_unpublished_overdue"]
    assert late["oldest_scheduled_age_s"] == 300 and len(calls) == 3
    (tmp_path / "reports" / legacy).mkdir()
    assert run(max_unpublished=6, max_analysis_age_s=300)["status"] == "verified"
    assert len(calls) == 6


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
