"""Replay a fixed one-second RX0 direct-stream capture, including its endpoint witness."""

import hashlib
import json
import struct
import zlib
from pathlib import Path

import numpy as np

from leo.contracts.starlink_frequency import (
    SECOND_XYZ_IF_HZ,
    SECOND_XYZ_RF_BANDWIDTH_HZ,
    second_xyz_tuning,
)

SCHEMA = "spf.fixed-direct-async-verification/v1"
RATE = 60_000_000
WIDTH = 1_500_000
SCIENCE = 40
REFILLS = SCIENCE + 1
RECEIVERS = {
    "ip:192.168.1.15": "104000b29905000e17000800065934759d",
    "ip:192.168.1.20": "1040005e0b100007100010000bf33a5d4d",
}
PROFILE = dict(
    requested_if_hz=SECOND_XYZ_IF_HZ,
    sample_rate_hz=RATE,
    rf_bandwidth_hz=SECOND_XYZ_RF_BANDWIDTH_HZ,
    gain_mode="manual",
    manual_gain_db=30,
    samples_per_frame=WIDTH,
    frames=REFILLS,
    bytes_per_complex=4,
    window_ms=1000,
    refill_us=25_000,
    science_frames=SCIENCE,
    witness_frames=1,
    requested_dma_buffers=32,
    mode="direct",
    prbs=False,
    drop_backlog=False,
    ring_frames=0,
)
SPC1 = struct.Struct("<IHHIIQQQQIIIIIIII")


def expected_profile(requested_if_hz, rf_bandwidth_hz=SECOND_XYZ_RF_BANDWIDTH_HZ):
    second_xyz_tuning(requested_if_hz, rf_bandwidth_hz)
    return dict(PROFILE, requested_if_hz=requested_if_hz, rf_bandwidth_hz=rf_bandwidth_hz)


def _check_capture(manifest, expected_serial):
    config = manifest["configuration"]
    if manifest["schema"] != "spf.liveoffload-attempt/v1" or any(
        manifest.get(k)
        for k in ("error", "errno", "failure_stage", "fatal_error", "cleanup_errors")
    ):
        raise ValueError("capture failed or the direct-stream manifest schema changed")
    serial = config["serial"]
    if (
        RECEIVERS.get(config["uri"]) != serial
        or not serial
        or (expected_serial is not None and serial != expected_serial)
    ):
        raise ValueError("unexpected capture radio identity")
    expected_config = expected_profile(config.get("requested_if_hz"), config.get("rf_bandwidth_hz"))
    if any(config.get(k) != v for k, v in expected_config.items()):
        raise ValueError("capture does not match the qualified one-second XYZ profile")
    caps = manifest["capabilities"]
    if (
        caps.get("hw_serial") != serial
        or caps.get("fw_version") != "v0.65-plutoplus-spf-wideband-fixed"
        or caps.get("iio,buffer-counter-metadata") != "1"
        or caps.get("iio,buffer-direct-async-exact-kernel-queue") != "1"
    ):
        raise ValueError("receiver identity, firmware or direct-async capabilities differ")
    expected = dict(
        rfic_rate_hz=RATE,
        fpga_rate_hz=RATE,
        fpga_decimation=1,
        rx_fir_enabled=False,
        capture_rates_available_hz=[RATE, RATE // 8],
        gain_mode="manual",
        hardware_gain_db=30,
        physical_scan_channels=["voltage0", "voltage1"],
        sample_size=4,
        formats=[dict(length=16, bits=12, shift=0, is_signed=True, is_be=False, repeat=1)] * 2,
    )
    before, after = manifest["attestation"], manifest["post_capture_attestation"]
    actual_if = before["actual_if_hz"]
    if abs(actual_if - config["requested_if_hz"]) > 4 or actual_if != after["actual_if_hz"]:
        raise ValueError("measured IF differs from the qualified tuning")
    for stage in (before, after):
        if stage.get("rf_bandwidth_hz") != expected_config["rf_bandwidth_hz"]:
            raise ValueError("RF bandwidth readback differs from the requested profile")
        if (
            any(stage.get(k) != v for k, v in expected.items())
            or stage["adc_gp_control"] & 1
            or f"RXSAMP:{RATE}" not in stage["rx_path_rates"].split()
        ):
            raise ValueError("RFIC/FPGA rate, physical RX0, bypass filters or gain not attested")
    restoration = manifest["restoration"]
    if (
        restoration.get("verified") is not True
        or not restoration.get("expected")
        or restoration["expected"] != restoration.get("observed")
    ):
        raise ValueError("receiver restoration unverified")
    if len(manifest["frames"]) != REFILLS:
        raise ValueError(f"expected {REFILLS} complete refills including the endpoint witness")
    arm = manifest["arm_monotonic_ns"]
    opened = manifest["open_returned_monotonic_ns"]
    dma_close = manifest["buffer_closed_monotonic_ns"]
    close = manifest["context_closed_monotonic_ns"]
    if not 0 < arm <= opened <= dma_close <= close:
        raise ValueError("inconsistent direct-stream timing")


def _counter(raw, index):
    if len(raw) != SPC1.size:
        raise ValueError(f"refill {index} native SPC1 length mismatch")
    (
        tag,
        version,
        size,
        features,
        flags,
        stream,
        seq,
        first,
        missing,
        samples,
        iq_bytes,
        mask,
        rate,
        offset,
        r1,
        r2,
        crc,
    ) = SPC1.unpack(raw)
    if crc != zlib.crc32(raw[:-4]):
        raise ValueError(f"refill {index} native SPC1 CRC mismatch")
    if (
        tag,
        version,
        size,
        features,
        flags,
        missing,
        samples,
        iq_bytes,
        mask,
        rate,
        offset,
        r1,
        r2,
    ) != (0x31435053, 1, 80, 7, 0x200010, 0, WIDTH, 4 * WIDTH, 3, RATE, 2, 0, 0):
        raise ValueError(f"refill {index} invalid direct RX0 SPC1 header, gap or geometry")
    if not stream or first + WIDTH > 2**64 - 1:
        raise ValueError(f"refill {index} invalid stream or sample counter")
    return stream, seq, first


def _statistics(data):
    codes = np.frombuffer(data, "<i2").reshape(-1, 2)
    low, high = int(codes.min()), int(codes.max())
    if low < -2048 or high > 2047:
        raise ValueError("IQ outside the attested signed 12-bit ADC range")
    # Most captures never touch either rail. Avoid allocating a full refill mask in that case.
    clipped_samples = clipped_components = 0
    if low == -2048 or high == 2047:
        rails = (codes == -2048) | (codes == 2047)
        clipped_components = int(np.count_nonzero(rails))
        clipped_samples = int(np.count_nonzero(rails[:, 0] | rails[:, 1]))
    return dict(
        complex_samples=len(codes),
        components=codes.size,
        adc_bits=12,
        adc_minimum=-2048,
        adc_maximum=2047,
        energy_sum=int(np.einsum("ij,ij->", codes, codes, dtype=np.int64)),
        peak_abs_component=max(-low, high),
        minimum_component=low,
        maximum_component=high,
        clipped_components=clipped_components,
        clipped_complex_samples=clipped_samples,
    )


def verify(directory, *, expected_serial=None):
    """Return a receipt independently derived from raw files. No input files are modified."""
    directory = Path(directory)
    manifest_raw = (directory / "capture.json").read_bytes()
    manifest = json.loads(manifest_raw)
    _check_capture(manifest, expected_serial)
    stems = [f"frame-{i:04d}" for i in range(REFILLS)]
    expected_files = {stem + suffix for stem in stems for suffix in (".ci16", ".metadata.bin")}
    if {p.name for p in directory.glob("frame-*")} != expected_files:
        raise ValueError("refill file inventory differs from 40 science refills and one witness")
    hashes, stats = [], []
    previous_copy = manifest["open_returned_monotonic_ns"]
    for i, (stem, row) in enumerate(zip(stems, manifest["frames"], strict=True)):
        raw = (directory / (stem + ".metadata.bin")).read_bytes()
        stream, seq, first = _counter(raw, i)
        if i == 0:
            stream_id, sequence0, origin = stream, seq, first
        if (stream, seq, first) != (stream_id, sequence0 + i, origin + i * WIDTH):
            raise ValueError(
                f"refill {i} stream, buffer sequence or hardware counter discontinuity"
            )
        copied = row["host_copy_finished_monotonic_ns"]
        if (
            not previous_copy
            <= row["returned_monotonic_ns"]
            <= copied
            <= manifest["buffer_closed_monotonic_ns"]
        ):
            raise ValueError(f"refill {i} host arrival/copy timing inconsistent")
        previous_copy = copied
        data = (directory / (stem + ".ci16")).read_bytes()
        if len(data) != WIDTH * 4:
            raise ValueError(f"refill {i} IQ byte count differs from SPC1")
        digest = hashlib.sha256(data).hexdigest()
        if digest != row["iq_sha256"] or hashlib.sha256(raw).hexdigest() != row["metadata_sha256"]:
            raise ValueError(f"refill {i} IQ or metadata hash mismatch")
        # A copied stale DMA block can acquire a fresh header and matching manifest hash.
        if digest in hashes:
            raise ValueError(f"refill {i} duplicates a natural-RF IQ payload")
        hashes.append(digest)
        stats.append(_statistics(data))
    config = manifest["configuration"]
    arm = manifest["arm_monotonic_ns"]
    clipped = sum(s["clipped_complex_samples"] for s in stats[:SCIENCE])
    return dict(
        schema=SCHEMA,
        verified=True,
        configuration=config,
        serial=config["serial"],
        uri=config["uri"],
        requested_if_hz=config["requested_if_hz"],
        actual_if_hz=manifest["attestation"]["actual_if_hz"],
        sample_rate_hz=RATE,
        rf_bandwidth_hz=manifest["attestation"]["rf_bandwidth_hz"],
        gain_mode=config["gain_mode"],
        hardware_gain_db=manifest["attestation"]["hardware_gain_db"],
        stream_id=stream_id,
        first_buffer_sequence=sequence0,
        first_sample_sequence=origin,
        end_sample_sequence=first,
        source_capture_sha256=hashlib.sha256(manifest_raw).hexdigest(),
        frames=SCIENCE,
        acquired_frames=REFILLS,
        samples_per_rx=WIDTH * SCIENCE,
        iq_bytes=WIDTH * 4 * SCIENCE,
        iq_sha256=hashes[:SCIENCE],
        per_frame_statistics=stats[:SCIENCE],
        adc_bits=12,
        clipped_samples=clipped,
        missing_samples=0,
        gap_boundaries=0,
        arm_to_dma_close_seconds=(manifest["buffer_closed_monotonic_ns"] - arm) / 1e9,
        arm_to_context_closed_seconds=(manifest["context_closed_monotonic_ns"] - arm) / 1e9,
        witness=dict(
            first_sample_sequence=first,
            buffer_sequence=seq,
            iq_bytes=WIDTH * 4,
            iq_sha256=hashes[-1],
            statistics=stats[-1],
        ),
    )


def verified_receipt(directory, *, expected_serial=None):
    """Reject a stale or edited receipt when reopening the capture for analysis."""
    saved = json.loads((Path(directory) / "verified.json").read_bytes())
    fresh = verify(directory, expected_serial=expected_serial)
    if saved != fresh:
        raise ValueError("saved one-second receipt differs from independently verified evidence")
    return fresh
