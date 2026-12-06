from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import IntEnum
from types import SimpleNamespace

import pytest

from leo.acquisition import adaptid04 as radio
from leo.storage.continuous_window import read_checkpoint
from tools import record_adaptid04 as recorder

RUN = "adaptive-id-20261206T210000Z-ab120034"


class State(IntEnum):
    COMPLETED = 1


@dataclass
class Terminal:
    state: State = State.COMPLETED
    error: int = 0
    planned: int = 8
    delivered: int = 8
    skipped: int = 0
    invalid: int = 0
    cancelled: int = 0
    iq_bytes: int = 8 * 200_000 * 2 * 4


@dataclass
class Restoration:
    fastlock_inactive: bool = True
    expected_kernel_buffers: int = 4
    observed_kernel_buffers: int = 4


def test_plan_matches_qualified_frequencies_and_layout():
    config, slots = radio.capture_plan()
    assert config.receiver_ids == (0, 1)
    assert (config.window_samples, config.gain_db, config.transition_budget_ms) == (200_000, 32, 20)
    assert len(slots) == len(config.targets) == 8
    assert [(s["channel"], s["role"]) for s in slots] == [
        (ch, role) for ch in range(1, 5) for role in ("edge", "id")
    ]
    assert [target.if_center_hz for target in config.targets] == [
        959_687_498,
        1_058_476_562,
        1_209_687_498,
        1_308_476_562,
        1_459_687_498,
        1_558_476_562,
        1_709_687_500,
        1_808_476_560,
    ]
    assert [s["profile_if_hz"] - s["nominal_if_hz"] for s in slots] == [-2, 0, -2, 0, -2, 0, 0, -2]


def test_pll_quantization_is_bounded_and_verified():
    writes = []
    radio.write_exact(writes.append, lambda: writes[-1] - 2, 1234)
    assert writes == [1234, 1233, 1235, 1232, 1236]
    with pytest.raises(RuntimeError, match="Cannot obtain exact LO"):
        radio.write_exact(writes.append, lambda: 1235, 1234)


def test_preparation_rejects_wrong_gain_and_wrong_tuning_before_start():
    config, _ = radio.capture_plan()

    @dataclass
    class Settings:
        sample_rate_hz: int = 10_000_000
        bandwidth_hz: int = 8_000_000
        channels: tuple = (0, 1)
        gain_modes: tuple = ("manual", "manual")
        gain_db: tuple = (32, 32)

    @dataclass
    class Target:
        channel: int
        profile: int
        frequency_hz: int
        profile_crc32: int = 42

    settings = Settings()
    profiles = [Target(i, i, t.if_center_hz) for i, t in enumerate(config.targets)]
    prep = SimpleNamespace(
        serial=radio.SERIAL,
        configured=settings,
        original=settings,
        setup=SimpleNamespace(rx_mask=3, targets=profiles),
        original_kernel_buffers=4,
        configured_kernel_buffers=16,
    )
    assert len(radio.preparation_receipt(prep, config)["prepared_profiles"]) == 8
    prep.configured = replace(settings, gain_modes=("fast_attack", "manual"))
    with pytest.raises(ValueError, match="gains"):
        radio.preparation_receipt(prep, config)
    prep.configured = settings
    profiles[7].frequency_hz += 2
    with pytest.raises(ValueError, match="profile table"):
        radio.preparation_receipt(prep, config)


@pytest.mark.parametrize("failure", [None, "count", "terminal", "restoration", "hardware"])
def test_capture_seals_evidence_and_releases_both_locks(tmp_path, monkeypatch, failure):
    import sys

    held = []

    @contextmanager
    def track(name):
        held.append(name)
        try:
            yield
        finally:
            held.remove(name)

    monkeypatch.setitem(
        sys.modules, "pluto_plus.radio_lock", SimpleNamespace(acquire_radio_lock=track)
    )
    monkeypatch.setattr(recorder, "lock", lambda _path, wait: track("station"))

    def record(source, config, writer, **kwargs):
        assert held == ["station", radio.SERIAL] and source.serial == radio.SERIAL
        assert kwargs["stop_after_seconds"] == 5
        assert kwargs["queue_bytes"] == 409_600_000
        kwargs["on_progress"]({"state": "running", "device_session": 111, "generation": 10})
        writer.durable_windows = 8
        writer.segment_index = 1
        if failure == "hardware":
            raise ConnectionError("failed to acquire device")
        terminal = replace(Terminal(), cancelled=int(failure == "terminal"))
        return SimpleNamespace(
            captured_windows=8,
            accepted_windows=8,
            written_windows=8 - int(failure == "count"),
            fault=None,
            terminal=terminal,
            restoration=Restoration(fastlock_inactive=failure != "restoration"),
        )

    monkeypatch.setattr(recorder, "run_continuous_recording", record)
    if failure:
        with pytest.raises((ValueError, ConnectionError)):
            recorder.capture(tmp_path, RUN, 5)
    else:
        assert recorder.capture(tmp_path, RUN, 5) == tmp_path / RUN
        with pytest.raises(FileExistsError):
            recorder.capture(tmp_path, RUN, 5)
    cp = read_checkpoint(tmp_path, RUN)
    assert cp.state == ("failed" if failure else "stopped")
    assert cp.device_session == 111 and cp.generation == 10
    if failure != "hardware":
        assert cp.host_restoration["fastlock_inactive"] == (failure != "restoration")
        assert cp.device_terminal["delivered"] == cp.durable_windows == 8
    assert not held
    assert (tmp_path / RUN / "radio-attempt.json").is_file()


def test_busy_station_before_hardware_leaves_no_radio_attempt(tmp_path, monkeypatch):
    import sys

    def busy(*args, **kwargs):
        raise BlockingIOError("station owner busy")

    monkeypatch.setattr(recorder, "lock", busy)
    monkeypatch.setitem(
        sys.modules, "pluto_plus.radio_lock", SimpleNamespace(acquire_radio_lock=busy)
    )
    with pytest.raises(BlockingIOError, match="station owner busy"):
        recorder.capture(tmp_path, RUN, 1)
    checkpoint = read_checkpoint(tmp_path, RUN)
    assert checkpoint.state == "failed" and checkpoint.host_restoration is None
    assert not (tmp_path / RUN / "radio-attempt.json").exists()
