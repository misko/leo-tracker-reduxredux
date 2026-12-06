"""Fixed-rate, counter-verified rooftop windows for the adaptiveID scanner."""

from __future__ import annotations

import re
import time
from contextlib import contextmanager
from dataclasses import dataclass

from leo.acquisition.starlink_tuning import starlink_edge_rf_center_frequency_hz

RATE = 10_000_000
WIDTH = 8_000_000
BLOCK_MS = 20
BLOCK_SAMPLES = RATE * BLOCK_MS // 1000
BLOCK_BYTES = 4 * BLOCK_SAMPLES
BANKS = {"1-4": (1, 2, 3, 4), "5-8": (5, 6, 7, 8)}


def frequencies(bank: str, edge: str) -> dict[int, dict[str, int]]:
    """Nominal tuner IFs; high-band conversion assumes an external 10.60 GHz LO."""
    lo = 9_750_000_000 if bank == "1-4" else 10_600_000_000
    return {
        channel: {
            "edge": starlink_edge_rf_center_frequency_hz(channel, edge) - lo,
            # D24 low ID + leading markers, nominal +98,789,062.5 Hz from lower pilot.
            "id": starlink_edge_rf_center_frequency_hz(channel, "lower") - lo + 98_789_062,
        }
        for channel in BANKS[bank]
    }


@dataclass
class Dwell:
    iq: bytearray
    metadata: bytes
    receipt: dict
    witness: bytearray


@dataclass(frozen=True)
class DualInterval:
    stream_id: int
    buffer_sequence: int
    first_sample_sequence: int
    missing_samples_before: int
    samples_per_channel: int
    iq_payload_bytes: int
    enabled_scan_mask: int
    channel_count: int
    ownership_epoch: int


def unpack_dual_metadata(raw, gain_db=None):
    """Read the native ABI-3 paired metadata, including its CRC and HOLD gain endpoints."""
    from pluto_plus.direct_radio.usb import MetadataFlags
    from pluto_plus.tandem import RadioMetadataV6, TandemState

    frame = RadioMetadataV6.unpack(raw)
    base, hold = frame.base, frame.tandem
    required = (
        MetadataFlags.SAMPLE_SEQUENCE_VALID
        | MetadataFlags.HARDWARE_SAMPLE_COUNTER_VALID
        | MetadataFlags.START_VALID
        | MetadataFlags.END_VALID
        | MetadataFlags.GAIN_DB_VALUES
    )
    if (
        not base.stream_id
        or base.enabled_scan_mask != 0x0F
        or base.channel_count != 2
        or base.flags & required != required
        or base.flags & (MetadataFlags.DEVICE_IIO_OVERFLOW | MetadataFlags.DUMMY_GAINS)
        or hold.tandem_state != TandemState.ARMED_HOLD
        or hold.tandem_fault_flags
        or hold.tandem_transition_count
        or hold.gain_events
        or hold.rx1_gain_index != hold.rx2_gain_index
    ):
        raise ValueError("paired metadata failed receiver, hardware counter, or HOLD checks")
    if gain_db is None:
        gain_db = hold.initial_gain_db
    if any(
        gain != gain_db
        for gain in (
            hold.initial_gain_db,
            base.rx1_gain_db_start,
            base.rx2_gain_db_start,
            base.rx1_gain_db_end,
            base.rx2_gain_db_end,
        )
    ):
        raise ValueError("paired metadata reports an unexpected receiver gain")
    return DualInterval(
        base.stream_id,
        base.buffer_sequence,
        base.first_sample_sequence,
        frame.missing_samples_before,
        base.samples_per_channel,
        base.iq_payload_bytes,
        base.enabled_scan_mask,
        base.channel_count,
        hold.ownership_epoch,
    )


def read_dwell(buf, count, decode, *, receiver_ids=(0,), clock=time.monotonic_ns):
    """Verify one guard block, all science blocks, and an exclusive-end witness."""
    previous = None
    first = None
    metadata_record_bytes = 0
    dual = receiver_ids == (0, 1)
    block_bytes = BLOCK_BYTES * len(receiver_ids)
    science = bytearray(count * block_bytes)
    metadata = bytearray()
    for index in range(count + 2):
        raw = buf.refill()
        block = decode(raw)
        part = buf.read()
        if (
            (not dual and block.sample_rate_hz != RATE)
            or block.samples_per_channel != BLOCK_SAMPLES
            or len(part) != block_bytes
            or block.iq_payload_bytes != block_bytes
            or block.buffer_sequence != index
            or block.missing_samples_before
        ):
            raise ValueError(f"invalid native IQ length or hardware metadata at refill {index}")
        if previous is not None and (
            block.stream_id != previous.stream_id
            or block.first_sample_sequence != previous.first_sample_sequence + BLOCK_SAMPLES
            or (dual and block.ownership_epoch != previous.ownership_epoch)
            or len(raw) != metadata_record_bytes
        ):
            raise ValueError(f"stream or sample counter discontinuity at refill {index}")
        metadata.extend(raw)
        if 0 < index <= count:
            start = (index - 1) * block_bytes
            science[start : start + block_bytes] = part
        if index == 0:
            first = block.first_sample_sequence
            metadata_record_bytes = len(raw)
        previous = block
    return Dwell(
        science,
        bytes(metadata),
        {
            "sample_count": count * BLOCK_SAMPLES,
            "stream_id": previous.stream_id,
            "guard_first_sample_counter": first,
            "guard_samples": BLOCK_SAMPLES,
            "first_sample_counter": first + BLOCK_SAMPLES,
            "end_sample_counter": previous.first_sample_sequence,
            "witness_first_sample_counter": previous.first_sample_sequence,
            "last_refill_monotonic_ns": clock(),
            **(
                dict(
                    receiver_ids=[0, 1],
                    rx_mask=3,
                    enabled_scan_mask=15,
                    bytes_per_time_sample=8,
                    metadata_format="SGM1-v6",
                    metadata_record_bytes=metadata_record_bytes,
                )
                if dual
                else {}
            ),
        },
        part,
    )


def _attest_dual(baseline, phy, adc, rx, rx_second, lo, scan, actual, gain_db):
    attr = baseline.attr
    path_rates = attr(phy, "rx_path_rates")
    available = list(map(int, attr(scan[0], "sampling_frequency_available").strip("[]").split()))
    gp_control = int(adc.reg_read(baseline.ADC_GP_CONTROL_REG)) & 0xFFFFFFFF
    if (
        int(attr(rx, "sampling_frequency")) != RATE
        or int(attr(scan[0], "sampling_frequency")) != RATE
        or available != [RATE, RATE // 8]
        or not re.search(rf"(?:^|\s)RXSAMP:{RATE}(?:\s|$)", path_rates)
        or int(attr(rx, "filter_fir_en"))
        or gp_control & 1
        or int(attr(rx, "rf_bandwidth")) != WIDTH
        or int(attr(lo, "frequency")) != actual
    ):
        raise RuntimeError("dual RX LO, bandwidth, or RFIC/FPGA clock readback differs")
    indexes = [ch.index for ch in scan]
    layout = baseline.formats(scan)
    if (
        indexes != [0, 1, 2, 3]
        or not all(ch.enabled for ch in scan)
        or int(adc.sample_size) != 8
        or any(tuple(f.values()) != (16, 12, 0, True, False, 1) for f in layout)
    ):
        raise RuntimeError("dual RX requires packed I0,Q0,I1,Q1 signed LE ADC samples")
    gains = [baseline.number(attr(ch, "hardwaregain")) for ch in (rx, rx_second)]
    modes = [attr(ch, "gain_control_mode") for ch in (rx, rx_second)]
    if gains != [gain_db, gain_db] or modes != ["manual", "manual"]:
        raise RuntimeError("dual RX manual gains did not read back on both receivers")
    return {
        "rfic_rate_hz": RATE,
        "fpga_rate_hz": RATE,
        "fpga_decimation": 1,
        "rx_path_rates": path_rates,
        "adc_gp_control": gp_control,
        "capture_rates_available_hz": available,
        "rx_fir_enabled": False,
        "actual_if_hz": actual,
        "rf_bandwidth_hz": WIDTH,
        "gain_mode": "manual",
        "hardware_gain_db": gains[0],
        "receiver_gains_db": gains,
        "receiver_gain_modes": modes,
        "physical_scan_channels": [ch.id for ch in scan],
        "scan_indexes": indexes,
        "receiver_ids": [0, 1],
        "rx_mask": 3,
        "enabled_scan_mask": 15,
        "sample_size": 8,
        "formats": layout,
    }


class Receiver:
    def __init__(self, iio, baseline, devices, gain_db, *, rx_second=None):
        self.iio = iio
        self.baseline = baseline
        self.devices = devices
        self.gain_db = gain_db
        self.rx_second = rx_second
        self.restoration = None

    def capture(self, requested_if_hz, dwell_ms):
        from pluto_plus.counter_metadata import CounterMetadataV1, pack_counter_request

        phy, adc, rx, lo, scan = self.devices
        tuned_ns = time.monotonic_ns()
        lo.attrs["frequency"].value = str(requested_if_hz)
        actual = int(self.baseline.attr(lo, "frequency"))
        if abs(actual - requested_if_hz) > 12:
            raise RuntimeError("AD9361 readback differs from requested IF by more than 12 Hz")
        cfg = dict(
            sample_rate_hz=RATE,
            requested_if_hz=actual,
            rf_bandwidth_hz=WIDTH,
            gain_mode="manual",
            manual_gain_db=self.gain_db,
        )
        if self.rx_second is None:
            attestation = self.baseline.attest(cfg, phy, adc, rx, lo, scan)
            receiver_ids = (0,)
            request = pack_counter_request(BLOCK_SAMPLES, RATE)
            capacity = 80
            decode = CounterMetadataV1.unpack
        else:
            from functools import partial

            from pluto_plus.tandem import TandemMode, TandemSessionRequestV1

            attestation = _attest_dual(
                self.baseline, phy, adc, rx, self.rx_second, lo, scan, actual, self.gain_db
            )
            receiver_ids = (0, 1)
            request = TandemSessionRequestV1(
                mode=TandemMode.HOLD, initial_gain_db=int(self.gain_db)
            ).pack(BLOCK_SAMPLES)
            capacity = 64 * 1024
            decode = partial(unpack_dual_metadata, gain_db=self.gain_db)
        count = dwell_ms // BLOCK_MS
        arm_utc_ns = time.time_ns()
        arm_ns = time.monotonic_ns()
        buf = self.iio.MetadataBuffer(
            adc,
            BLOCK_SAMPLES,
            request,
            metadata_capacity=capacity,
            direct_async_frames=count + 2,
            drop_backlog_on_overrun=False,
        )
        try:
            if self.rx_second is not None and buf.step != 8:
                raise RuntimeError("dual RX DMA stride differs from eight bytes")
            data = read_dwell(buf, count, decode, receiver_ids=receiver_ids)
        finally:
            buf.close()
        if int(self.baseline.attr(lo, "frequency")) != actual:
            raise RuntimeError("LO changed during a fixed-frequency dwell")
        data.receipt.update(
            requested_if_hz=requested_if_hz,
            actual_if_hz=actual,
            arm_utc_ns=arm_utc_ns,
            arm_monotonic_ns=arm_ns,
            tune_started_monotonic_ns=tuned_ns,
            attestation=attestation,
        )
        return data


def _restore_primary(baseline, saved, devices):
    """Restore the exact observable LO. An AD9361 readback can quantize twice on rewrite."""
    try:
        return baseline.restore(saved, *devices)
    except RuntimeError as exc:
        if str(exc) != "RX restoration did not read back exactly":
            raise
        expected = dict(saved)
        observed = baseline.snapshot(*devices)
        if expected["gain_mode"] != "manual":
            expected.pop("gain")
            observed.pop("gain")
        mismatch = {key for key in expected if observed[key] != expected[key]}
        if mismatch != {"frequency"}:
            raise
        target = int(expected["frequency"])
        delta = target - int(observed["frequency"])
        if not 0 < abs(delta) <= 12:
            raise
        # Search adjacent integer requests on the low/high side indicated by the readback.
        # The result must exactly equal the saved readback on every verified setting.
        lo = devices[3]
        direction = 1 if delta > 0 else -1
        for step in range(1, 13):
            requested = target + direction * step
            lo.attrs["frequency"].value = str(requested)
            actual = int(baseline.attr(lo, "frequency"))
            if actual == target:
                observed = baseline.snapshot(*devices)
                if expected["gain_mode"] != "manual":
                    observed.pop("gain")
                if observed != expected:
                    raise
                return dict(
                    verified=True,
                    expected=expected,
                    observed=observed,
                    restore_lo_request_hz=requested,
                )
            if (actual - target) * direction > 0:
                break
        lo.attrs["frequency"].value = str(target)
        raise


@contextmanager
def open_receiver(host, serial, gain_db, baseline, *, receiver_ids=(0,)):
    """The caller owns the station lock. Attest and restore under the serial lock."""
    from pluto_plus.hardware.preflight import verify_metadata_runtime
    from pluto_plus.radio_lock import acquire_radio_lock

    if receiver_ids not in ((0,), (0, 1)):
        raise ValueError("adaptiveID supports RX0 or simultaneous RX0 and RX1")
    dual = receiver_ids == (0, 1)
    if dual and (int(gain_db) != gain_db or not 0 <= gain_db <= 62):
        raise ValueError("paired HOLD gain must be an integer from 0 to 62 dB")
    verify_metadata_runtime(3)
    import iio

    with acquire_radio_lock(serial):
        ctx = iio.Context(f"ip:{host}")
        try:
            if (
                ctx.attrs.get("hw_serial") != serial
                or ctx.attrs.get("fw_version") != "v0.65-plutoplus-spf-wideband-fixed"
                or (dual and ctx.attrs.get("iio,buffer-metadata") != "3")
                or (not dual and ctx.attrs.get("iio,buffer-counter-metadata") != "1")
            ):
                raise RuntimeError(
                    "radio identity, firmware or counter-metadata capability differs"
                )
            phy, adc = ctx.find_device("ad9361-phy"), ctx.find_device("cf-ad9361-lpc")
            scan = sorted(
                (ch for ch in adc.channels if ch.scan_element and not ch.output),
                key=lambda ch: ch.id,
            )
            if [ch.id for ch in scan] != [f"voltage{i}" for i in range(2 * len(receiver_ids))]:
                raise RuntimeError(f"radio scan topology differs from required RX {receiver_ids}")
            rx, lo = phy.find_channel("voltage0", False), phy.find_channel("altvoltage0", True)
            rx_second = phy.find_channel("voltage1", False) if dual else None
            if dual and rx_second is None:
                raise RuntimeError("second AD9361 physical receiver is unavailable")
            devices = (phy, adc, rx, lo, scan)
            saved = baseline.snapshot(*devices)
            receiver = Receiver(iio, baseline, devices, gain_db, rx_second=rx_second)
            if dual:
                prior_mode = baseline.attr(rx_second, "gain_control_mode")
                prior_gain = baseline.number(baseline.attr(rx_second, "hardwaregain"))
            try:
                rx.attrs["filter_fir_en"].value = "0"
                rx.attrs["sampling_frequency"].value = str(RATE)
                scan[0].attrs["sampling_frequency"].value = str(RATE)
                rx.attrs["rf_bandwidth"].value = str(WIDTH)
                for lane in (rx, rx_second) if dual else (rx,):
                    lane.attrs["gain_control_mode"].value = "manual"
                    lane.attrs["hardwaregain"].value = str(gain_db)
                for ch in scan:
                    ch.enabled = True
                adc.set_kernel_buffers_count(8)
                if int(adc.kernel_buffers_count) != 8:
                    raise RuntimeError("kernel buffer count did not read back as eight")
                yield receiver
            finally:
                receiver.restoration = {"verified": False, "expected": saved}
                try:
                    try:
                        restored = (
                            _restore_primary(baseline, saved, devices)
                            if dual
                            else baseline.restore(saved, *devices)
                        )
                    finally:
                        # Gain tables depend on the LO. Restore the second lane after
                        # the common LO returns to the original band.
                        if dual:
                            rx_second.attrs["gain_control_mode"].value = prior_mode
                            if prior_mode == "manual":
                                rx_second.attrs["hardwaregain"].value = str(prior_gain)
                            mode = baseline.attr(rx_second, "gain_control_mode")
                            gain = baseline.number(baseline.attr(rx_second, "hardwaregain"))
                            receiver.restoration["rx1"] = {
                                "gain_mode": mode,
                                "hardware_gain_db": gain,
                                "expected_mode": prior_mode,
                                "expected_manual_gain_db": prior_gain
                                if prior_mode == "manual"
                                else None,
                            }
                            if mode != prior_mode or (
                                prior_mode == "manual" and gain != prior_gain
                            ):
                                raise RuntimeError("second RX gain restoration did not read back")
                except Exception as exc:
                    receiver.restoration["error"] = str(exc)
                    receiver.restoration["observed"] = baseline.snapshot(*devices)
                    raise
                if dual:
                    restored["rx1"] = receiver.restoration["rx1"]
                receiver.restoration = restored
        finally:
            ctx.close()
