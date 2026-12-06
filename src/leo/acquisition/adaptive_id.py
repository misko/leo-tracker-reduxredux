"""Fixed-rate single-RX windows for the host-scheduled adaptiveID scanner."""

from __future__ import annotations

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


def read_dwell(buf, count, decode, *, clock=time.monotonic_ns):
    """Verify one guard block, all science blocks, and an exclusive-end witness."""
    previous = None
    first = None
    science = bytearray(count * BLOCK_BYTES)
    metadata = bytearray()
    for index in range(count + 2):
        raw = buf.refill()
        block = decode(raw)
        part = buf.read()
        if (
            block.sample_rate_hz != RATE
            or block.samples_per_channel != BLOCK_SAMPLES
            or len(part) != BLOCK_BYTES
            or block.iq_payload_bytes != BLOCK_BYTES
            or block.buffer_sequence != index
            or block.missing_samples_before
        ):
            raise ValueError(f"invalid native IQ length or hardware metadata at refill {index}")
        if previous is not None and (
            block.stream_id != previous.stream_id
            or block.first_sample_sequence != previous.first_sample_sequence + BLOCK_SAMPLES
        ):
            raise ValueError(f"stream or sample counter discontinuity at refill {index}")
        metadata.extend(raw)
        if 0 < index <= count:
            start = (index - 1) * BLOCK_BYTES
            science[start : start + BLOCK_BYTES] = part
        if index == 0:
            first = block.first_sample_sequence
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
        },
        part,
    )


class Receiver:
    def __init__(self, iio, baseline, devices, gain_db):
        self.iio = iio
        self.baseline = baseline
        self.devices = devices
        self.gain_db = gain_db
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
        attestation = self.baseline.attest(cfg, phy, adc, rx, lo, scan)
        count = dwell_ms // BLOCK_MS
        arm_utc_ns = time.time_ns()
        arm_ns = time.monotonic_ns()
        buf = self.iio.MetadataBuffer(
            adc,
            BLOCK_SAMPLES,
            pack_counter_request(BLOCK_SAMPLES, RATE),
            metadata_capacity=80,
            direct_async_frames=count + 2,
            drop_backlog_on_overrun=False,
        )
        try:
            data = read_dwell(buf, count, CounterMetadataV1.unpack)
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


@contextmanager
def open_receiver(host, serial, gain_db, baseline):
    """The caller owns the station lock. Attest and restore under the serial lock."""
    from pluto_plus.hardware.preflight import verify_metadata_runtime
    from pluto_plus.radio_lock import acquire_radio_lock

    verify_metadata_runtime(3)
    import iio

    with acquire_radio_lock(serial):
        ctx = iio.Context(f"ip:{host}")
        try:
            if (
                ctx.attrs.get("hw_serial") != serial
                or ctx.attrs.get("fw_version") != "v0.65-plutoplus-spf-wideband-fixed"
                or ctx.attrs.get("iio,buffer-counter-metadata") != "1"
            ):
                raise RuntimeError(
                    "radio identity, firmware or counter-metadata capability differs"
                )
            phy, adc = ctx.find_device("ad9361-phy"), ctx.find_device("cf-ad9361-lpc")
            scan = sorted(
                (ch for ch in adc.channels if ch.scan_element and not ch.output),
                key=lambda ch: ch.id,
            )
            if [ch.id for ch in scan] != ["voltage0", "voltage1"]:
                raise RuntimeError("adaptiveID requires physical 1R1T RX0")
            rx, lo = phy.find_channel("voltage0", False), phy.find_channel("altvoltage0", True)
            devices = (phy, adc, rx, lo, scan)
            saved = baseline.snapshot(*devices)
            receiver = Receiver(iio, baseline, devices, gain_db)
            try:
                rx.attrs["filter_fir_en"].value = "0"
                rx.attrs["sampling_frequency"].value = str(RATE)
                scan[0].attrs["sampling_frequency"].value = str(RATE)
                rx.attrs["rf_bandwidth"].value = str(WIDTH)
                rx.attrs["gain_control_mode"].value = "manual"
                rx.attrs["hardwaregain"].value = str(gain_db)
                for ch in scan:
                    ch.enabled = True
                adc.set_kernel_buffers_count(8)
                if int(adc.kernel_buffers_count) != 8:
                    raise RuntimeError("kernel buffer count did not read back as eight")
                yield receiver
            finally:
                receiver.restoration = baseline.restore(saved, *devices)
        finally:
            ctx.close()
