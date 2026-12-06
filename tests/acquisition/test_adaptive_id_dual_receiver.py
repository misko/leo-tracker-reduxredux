import struct
import sys
import zlib
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from pluto_plus.direct_radio.usb import (
    GainObservationFlags,
    GainObservationV3,
    MetadataFeatures,
    MetadataFlags,
    RadioMetadataV3,
    SampleFormat,
)
from pluto_plus.tandem import (
    HEADER_PREFIX_BYTES_V3,
    TANDEM_METADATA_VALID_FLAG,
    TandemGainTable,
    TandemState,
)

from leo.acquisition.adaptive_id import (
    BLOCK_SAMPLES,
    RATE,
    WIDTH,
    _restore_primary,
    open_receiver,
    read_dwell,
    unpack_dual_metadata,
)


@pytest.mark.parametrize("fault", (None, "bandwidth", "unreachable"))
def test_exact_lo_readback_after_returning_from_another_tuning(fault):
    desired = 1_328_046_872
    requests = []

    # Observed same-radio round trip from an unrelated LO. The original tuning
    # was 1,328,046,875 requested / 1,328,046,872 actual.
    class QuantizedLo:
        @property
        def value(self):
            delta = requests[-1] - desired
            if fault == "unreachable":
                return str(desired - 2 if delta < 2 else desired + 4)
            return str(desired - 2 if delta < 2 else desired)

        @value.setter
        def value(self, request):
            requests.append(int(request))

    lo = SimpleNamespace(attrs={"frequency": QuantizedLo()})
    saved = {"frequency": str(desired), "gain_mode": "manual", "gain": 32.0, "bandwidth": "8000000"}

    def restore(*_args):
        lo.attrs["frequency"].value = str(desired)
        raise RuntimeError("RX restoration did not read back exactly")

    def snapshot(*_args):
        out = dict(saved, frequency=lo.attrs["frequency"].value)
        if fault == "bandwidth":
            out["bandwidth"] = "4000000"
        return out

    baseline = SimpleNamespace(
        restore=restore, snapshot=snapshot, attr=lambda channel, key: channel.attrs[key].value
    )
    if fault is None:
        result = _restore_primary(baseline, saved, (None, None, None, lo, []))
        assert result["verified"] and result["observed"] == result["expected"] == saved
        assert result["restore_lo_request_hz"] == desired + 2
        return
    with pytest.raises(RuntimeError, match="did not read back exactly"):
        _restore_primary(baseline, saved, (None, None, None, lo, []))
    assert requests[-1] == desired
    if fault == "bandwidth":
        assert requests == [desired]


def native_hold_frame(index, *, mask=15, rx2_gain=40, epoch=17):
    first = 450 + index * BLOCK_SAMPLES
    observation = GainObservationV3(
        first,
        first + 1,
        100,
        GainObservationFlags.VALID | GainObservationFlags.SAMPLE_INTERVAL_VALID,
        58,
        58,
        40,
        40,
    )
    base = RadioMetadataV3(
        features=MetadataFeatures(0xFF),
        flags=(
            MetadataFlags.START_VALID
            | MetadataFlags.END_VALID
            | MetadataFlags.SAMPLE_SEQUENCE_VALID
            | MetadataFlags.HARDWARE_SAMPLE_COUNTER_VALID
            | MetadataFlags.GAIN_DB_VALUES
            | MetadataFlags.GAIN_FULL_TABLE_MODE
            | MetadataFlags.FPGA_EVENTS_VALID
            | MetadataFlags.GAIN_OBSERVATIONS_VALID
        ),
        stream_id=11,
        buffer_sequence=index,
        first_sample_sequence=first,
        samples_per_channel=BLOCK_SAMPLES,
        iq_payload_bytes=8 * BLOCK_SAMPLES,
        enabled_scan_mask=15,
        sample_format=SampleFormat.CS16_LE_TIME_INTERLEAVED,
        channel_count=2,
        rx1_gain_db_start=40,
        rx2_gain_db_start=rx2_gain,
        rx1_gain_db_end=40,
        rx2_gain_db_end=rx2_gain,
        gain_observation_interval_samples=BLOCK_SAMPLES,
        gain_observation_capacity=1,
        gain_observations=(observation,),
        gain_event_capacity=1,
    )
    packed = base.pack()
    extension = struct.pack(
        "<IIIIIIiiiBBBBi3I",
        epoch,
        int(TandemState.ARMED_HOLD),
        0,
        0,
        int(TandemGainTable.MHZ_1300_4000),
        0x30313A14,
        0,
        62,
        40,
        0,
        76,
        58,
        58,
        42000,
        0,
        0,
        0,
    )
    raw = bytearray(packed[:HEADER_PREFIX_BYTES_V3] + extension + packed[HEADER_PREFIX_BYTES_V3:])
    struct.pack_into(
        "<HHII", raw, 4, 6, len(raw), 0xFFF, int(base.flags) | TANDEM_METADATA_VALID_FLAG
    )
    if mask != 15:
        struct.pack_into("<II", raw, 44, 4 * BLOCK_SAMPLES, mask)
        raw[54] = 1
    raw[-4:] = bytes(4)
    struct.pack_into("<I", raw, len(raw) - 4, zlib.crc32(raw))
    return bytes(raw)


def test_native_paired_metadata_validates_layout_gain_and_crc():
    raw = native_hold_frame(0)
    frame = unpack_dual_metadata(raw, gain_db=40)
    assert frame.first_sample_sequence == 450
    assert (frame.channel_count, frame.enabled_scan_mask, frame.iq_payload_bytes) == (
        2,
        15,
        BLOCK_SAMPLES * 8,
    )
    with pytest.raises(ValueError, match="gain"):
        unpack_dual_metadata(raw, gain_db=39)
    with pytest.raises(ValueError, match="HOLD"):
        unpack_dual_metadata(native_hold_frame(0, mask=3))
    with pytest.raises(Exception, match="CRC"):
        unpack_dual_metadata(raw[:-4] + b"bad!")


class DualBuffer:
    step = 8

    def __init__(self, *args, epoch_change=False, **kwargs):
        self.index = -1
        self.epoch_change = epoch_change
        self.closed = False

    def refill(self):
        self.index += 1
        return native_hold_frame(self.index, epoch=17 + (self.epoch_change and self.index == 2))

    def read(self):
        return struct.pack("<4h", self.index, 102, 203, 304) * BLOCK_SAMPLES

    def close(self):
        self.closed = True


def test_two_receivers_share_guard_science_and_witness_counter():
    data = read_dwell(DualBuffer(), 1, unpack_dual_metadata, receiver_ids=(0, 1))
    assert len(data.iq) == BLOCK_SAMPLES * 8
    assert struct.unpack_from("<4h", data.iq) == (1, 102, 203, 304)
    assert struct.unpack_from("<4h", data.witness) == (2, 102, 203, 304)
    assert (
        data.receipt["first_sample_counter"] + BLOCK_SAMPLES == data.receipt["end_sample_counter"]
    )
    assert data.receipt["metadata_format"] == "SGM1-v6"
    assert len(data.metadata) == 3 * data.receipt["metadata_record_bytes"]
    with pytest.raises(ValueError, match="discontinuity"):
        read_dwell(DualBuffer(epoch_change=True), 1, unpack_dual_metadata, receiver_ids=(0, 1))


def test_open_dual_programs_both_and_restores_after_capture_error(monkeypatch):
    import pluto_plus.hardware.preflight
    import pluto_plus.radio_lock

    def device(**attrs):
        return SimpleNamespace(attrs={k: SimpleNamespace(value=str(v)) for k, v in attrs.items()})

    rx0 = device(
        filter_fir_en=1,
        sampling_frequency=20_000_000,
        rf_bandwidth=4_000_000,
        gain_control_mode="slow_attack",
        hardwaregain=15,
    )
    rx1 = device(gain_control_mode="manual", hardwaregain=28)
    lo = device(frequency=1_000_000_000)
    phy = device(rx_path_rates=f"RXSAMP:{RATE}")
    phy.find_channel = lambda name, output: {
        ("voltage0", False): rx0,
        ("voltage1", False): rx1,
        ("altvoltage0", True): lo,
    }[(name, output)]
    scan = []
    for i in range(4):
        ch = device(sampling_frequency=RATE, sampling_frequency_available=f"{RATE} {RATE // 8}")
        ch.id, ch.index, ch.scan_element, ch.output, ch.enabled = (
            f"voltage{i}",
            i,
            True,
            False,
            False,
        )
        scan.append(ch)
    adc = SimpleNamespace(
        channels=scan, kernel_buffers_count=4, sample_size=8, reg_read=lambda _reg: 0
    )
    adc.set_kernel_buffers_count = lambda value: setattr(adc, "kernel_buffers_count", value)
    ctx = SimpleNamespace(
        attrs={
            "hw_serial": "x",
            "fw_version": "v0.65-plutoplus-spf-wideband-fixed",
            "iio,buffer-metadata": "3",
        },
        find_device=lambda name: {"ad9361-phy": phy, "cf-ad9361-lpc": adc}[name],
        close=lambda: None,
    )
    opened = []

    def buffer(adc, count, request, **opts):
        assert count == BLOCK_SAMPLES and request[:4] == b"SPFT"
        assert opts == dict(
            metadata_capacity=65536, direct_async_frames=3, drop_backlog_on_overrun=False
        )
        result = DualBuffer()
        opened.append(result)
        return result

    monkeypatch.setitem(
        sys.modules, "iio", SimpleNamespace(Context=lambda _uri: ctx, MetadataBuffer=buffer)
    )
    monkeypatch.setattr(pluto_plus.hardware.preflight, "verify_metadata_runtime", lambda _abi: None)
    monkeypatch.setattr(pluto_plus.radio_lock, "acquire_radio_lock", lambda _serial: nullcontext())

    def snapshot(*_args):
        return (
            {key: attr.value for key, attr in rx0.attrs.items()},
            lo.attrs["frequency"].value,
            adc.kernel_buffers_count,
            [ch.enabled for ch in scan],
        )

    def restore(saved, *_args):
        values, lo.attrs["frequency"].value, adc.kernel_buffers_count, states = saved
        for key, val in values.items():
            rx0.attrs[key].value = val
        for ch, enabled in zip(scan, states, strict=True):
            ch.enabled = enabled
        return {"verified": True}

    baseline = SimpleNamespace(
        attr=lambda chan, key: chan.attrs[key].value,
        number=float,
        snapshot=snapshot,
        restore=restore,
        ADC_GP_CONTROL_REG=0x800000BC,
        formats=lambda scan: [
            dict(length=16, bits=12, shift=0, is_signed=True, is_be=False, repeat=1) for _ in scan
        ],
    )
    initial = snapshot()
    with (
        pytest.raises(RuntimeError, match="injected later failure"),
        open_receiver("dev", "x", 40, baseline, receiver_ids=(0, 1)) as radio,
    ):
        data = radio.capture(1_208_000_000, 20)
        assert data.receipt["attestation"]["receiver_gains_db"] == [40, 40]
        assert data.receipt["attestation"]["rf_bandwidth_hz"] == WIDTH
        assert data.receipt["attestation"]["scan_indexes"] == [0, 1, 2, 3]
        raise RuntimeError("injected later failure")
    assert radio.restoration["verified"] and radio.restoration["rx1"]["hardware_gain_db"] == 28
    assert initial == snapshot() and opened[0].closed
    assert rx1.attrs["gain_control_mode"].value == "manual"
    assert float(rx1.attrs["hardwaregain"].value) == 28.0
