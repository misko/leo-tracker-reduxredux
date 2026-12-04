import ctypes
import errno
import hashlib
import json
from collections import defaultdict
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from leo.contracts.starlink_frequency import DIRECT_XYZ_IF_HZ
from tools import rooftop_direct1000 as direct


def test_configuration_matches_qualified_profile_and_station():
    bench = SimpleNamespace(HOST="192.168.1.15", SERIAL="fixture-serial")

    def configuration(*, rate, bandwidth, gain_db):
        assert bandwidth == 56_000_000  # The pinned host template supports this bandwidth.
        return dict(
            sample_rate_hz=rate,
            rf_bandwidth_hz=bandwidth,
            gain_mode="manual",
            manual_gain_db=gain_db,
            samples_per_frame=rate // 40,
            bytes_per_complex=4,
            uri="ip:192.168.1.15",
            serial="fixture-serial",
        )

    capture = SimpleNamespace(configuration=configuration)
    config = direct.configuration(bench, capture)
    assert config["requested_if_hz"] == 1_342_343_750
    assert config["sample_rate_hz"] == 60_000_000 and config["rf_bandwidth_hz"] == 56_000_000
    assert config["sample_rate_hz"] == config["science_frames"] * config["samples_per_frame"]
    assert config["science_frames"] == 40 and config["frames"] == 41
    assert config["requested_dma_buffers"] == 32 and config["drop_backlog"] is False
    assert config["gain_mode"] == "manual" and config["manual_gain_db"] == 30
    tight = direct.configuration(
        bench, capture, requested_if_hz=DIRECT_XYZ_IF_HZ, rf_bandwidth_hz=49_680_000
    )
    assert tight == dict(config, requested_if_hz=DIRECT_XYZ_IF_HZ, rf_bandwidth_hz=49_680_000)
    with pytest.raises(ValueError):
        direct.configuration(bench, capture, rf_bandwidth_hz=49_680_000)
    bench.HOST = "192.168.1.20"
    with pytest.raises(ValueError, match="different radios"):
        direct.configuration(bench, capture)


@pytest.mark.parametrize(
    ("fail_at", "requested_if_hz", "rf_bandwidth_hz"),
    [
        (v, direct.XYZ_IF_HZ, 56_000_000)
        for v in (None, 2, "open", "serial", "truncate", "configure", "restore")
    ]
    + [(None, DIRECT_XYZ_IF_HZ, 49_680_000)],
)
def test_direct_session_preserves_copies_and_restores_before_persistence(
    tmp_path, monkeypatch, fail_at, requested_if_hz, rf_bandwidth_hz
):
    # Use small payloads to check all 41 reuses of a single libiio pointer.
    directory, serial = tmp_path / "attempt", "fixture-serial"
    config = dict(
        serial=serial,
        uri="ip:fixture",
        requested_if_hz=requested_if_hz,
        sample_rate_hz=60_000_000,
        rf_bandwidth_hz=rf_bandwidth_hz,
        samples_per_frame=4,
        bytes_per_complex=4,
        frames=41,
        requested_dma_buffers=32,
        gain_mode="manual",
        manual_gain_db=30,
    )
    trace = []

    def channel(name):
        return SimpleNamespace(
            id=name,
            attrs=defaultdict(SimpleNamespace),
            scan_element=True,
            output=False,
            enabled=False,
        )

    scan = [channel("voltage0"), channel("voltage1")]
    rf, lo = channel("voltage0"), channel("altvoltage0")
    phy = SimpleNamespace(find_channel=lambda _name, output: lo if output else rf)
    adc = SimpleNamespace(channels=scan)
    adc.set_kernel_buffers_count = lambda count: setattr(
        adc, "kernel_buffers_count", 4 if fail_at == "configure" else count
    )
    context = SimpleNamespace(
        attrs={
            "hw_serial": "wrong" if fail_at == "serial" else serial,
            "fw_version": direct.FIRMWARE,
            "iio,buffer-counter-metadata": "1",
            "iio,buffer-direct-async-exact-kernel-queue": "1",
        },
        set_timeout=lambda ms: None,
        find_device=lambda name: adc if name == "cf-ad9361-lpc" else phy,
        close=lambda: trace.append("context-closed"),
    )
    buffer = ctypes.create_string_buffer(16)
    shared_metadata = bytearray(80)
    index = -1

    def refill():
        nonlocal index
        index += 1
        if index == fail_at:
            raise OSError(errno.EOVERFLOW, "test overflow")
        assert not list(directory.iterdir())
        ctypes.memset(ctypes.addressof(buffer), index, 16)
        shared_metadata[:] = bytes([index]) * 80
        return shared_metadata

    def open_buffer(device, samples, request, **options):
        assert device is adc and samples == 4
        assert list(direct.REQUEST.unpack(request)) == [
            0x43465053,
            1,
            32,
            7,
            3,
            60_000_000,
            samples,
            0,
            0,
        ]
        assert options == dict(
            metadata_capacity=80, direct_async_frames=41, drop_backlog_on_overrun=False
        )
        assert adc.kernel_buffers_count == 32
        assert (
            rf.attrs["sampling_frequency"].value
            == scan[0].attrs["sampling_frequency"].value
            == "60000000"
        )
        assert rf.attrs["filter_fir_en"].value == "0"
        assert rf.attrs["rf_bandwidth"].value == str(rf_bandwidth_hz)
        assert lo.attrs["frequency"].value == str(requested_if_hz)
        assert (
            rf.attrs["gain_control_mode"].value == "manual"
            and rf.attrs["hardwaregain"].value == "30"
        )
        assert all(ch.enabled for ch in scan)
        trace.append("opened")
        if fail_at == "open":
            raise OSError(errno.EOVERFLOW, "test open")
        return SimpleNamespace(
            _buffer=buffer, refill=refill, close=lambda: trace.append("dma-closed")
        )

    iio = SimpleNamespace(
        Context=lambda uri: context,
        MetadataBuffer=open_buffer,
        _buffer_start=ctypes.addressof,
        _buffer_end=lambda buf: ctypes.addressof(buf) + (12 if fail_at == "truncate" else 16),
    )

    @contextmanager
    def guard(path, *, seconds):
        assert path == tmp_path / "ledger" and seconds == 32
        trace.append("guard")
        yield

    @contextmanager
    def radio_lock(expected_serial):
        assert trace == ["guard"] and expected_serial == serial
        trace.append("locked")
        yield

    def restore(saved, *_devices):
        assert not list(directory.iterdir())
        trace.append("restored")
        return {"expected": saved, "observed": saved, "verified": fail_at != "restore"}

    def save(path, data):
        assert "context-closed" in trace
        path.write_text(json.dumps(data))

    bench = SimpleNamespace(SERIAL=serial, save=save)
    capture = SimpleNamespace(
        snapshot=lambda *_: {"initial": 1}, attest=lambda *_: {}, restore=restore
    )
    monkeypatch.setattr(direct, "_runtime", lambda: (iio, radio_lock))

    def configuration(*args, requested_if_hz, rf_bandwidth_hz):
        assert (requested_if_hz, rf_bandwidth_hz) == (
            config["requested_if_hz"],
            config["rf_bandwidth_hz"],
        )
        return config

    monkeypatch.setattr(direct, "configuration", configuration)
    settings = dict(requested_if_hz=requested_if_hz, rf_bandwidth_hz=rf_bandwidth_hz)
    if fail_at is None:
        record = direct.record_direct(
            directory, tmp_path / "ledger", bench, capture, guard, **settings
        )
        bracket = json.loads((directory / "host-utc-bracket.json").read_bytes())
        assert (
            bracket["source_capture_sha256"]
            == hashlib.sha256((directory / "capture.json").read_bytes()).hexdigest()
        )
        assert record["arm_monotonic_ns"] <= record["open_returned_monotonic_ns"]
        assert (
            record["frames"][-1]["host_copy_finished_monotonic_ns"]
            <= record["buffer_closed_monotonic_ns"]
        )
        assert len(record["frames"]) == 41 and record["failure_stage"] is None
        for i, hashes in enumerate(record["frames"]):
            frame = (directory / f"frame-{i:04d}.ci16").read_bytes()
            metadata = (directory / f"frame-{i:04d}.metadata.bin").read_bytes()
            assert frame == bytes([i]) * 16 and metadata == bytes([i]) * 80
            assert hashes["iq_sha256"] == hashlib.sha256(frame).hexdigest()
            assert hashes["metadata_sha256"] == hashlib.sha256(metadata).hexdigest()
    else:
        with pytest.raises((RuntimeError, ValueError, OSError)):
            direct.record_direct(directory, tmp_path / "ledger", bench, capture, guard, **settings)
        record = json.loads((directory / "capture.json").read_bytes())
        expected_stage = {
            2: "refill-2",
            "open": "open",
            "serial": "connect",
            "truncate": "refill-0",
            "configure": "configure",
            "restore": "restore",
        }
        assert record["failure_stage"] == expected_stage[fail_at]
        assert record["copied_refills"] == {2: 2, "restore": 41}.get(fail_at, 0)
        assert len(record["frames"]) == (2 if fail_at == 2 else 0) and record["error"]
        if fail_at == "restore":
            assert not list(directory.glob("*.ci16"))
        assert not (directory / "host-utc-bracket.json").exists()
    if "dma-closed" in trace:
        assert trace.index("dma-closed") < trace.index("restored")
    if fail_at != "serial":
        assert trace.index("restored") < trace.index("context-closed")
    else:
        assert scan[0].enabled is False and "restored" not in trace
