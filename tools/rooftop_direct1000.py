"""Finite direct-async capture of one second at the channel 2 XYZ tuning."""

import ctypes
import hashlib
import struct
import time

from leo.contracts.starlink_frequency import (
    SECOND_XYZ_IF_HZ,
    SECOND_XYZ_RF_BANDWIDTH_HZ,
    second_xyz_tuning,
)

REQUEST = struct.Struct("<IHHIIIIII")
GUARD_SECONDS = 32  # Qualified slot watchdog allowance including receiver cleanup.
XYZ_IF_HZ = SECOND_XYZ_IF_HZ
FIRMWARE = "v0.65-plutoplus-spf-wideband-fixed"
CAPTURE_SCHEMA = "spf.liveoffload-attempt/v1"


def configuration(
    bench, capture, *, requested_if_hz=XYZ_IF_HZ, rf_bandwidth_hz=SECOND_XYZ_RF_BANDWIDTH_HZ
):
    """Use the selected station's serial-bound v0.65 RFIC and sample geometry."""
    second_xyz_tuning(requested_if_hz, rf_bandwidth_hz)
    # This pinned bench template supplies geometry and identity. The station applies
    # its validated IF and RF bandwidth below, then attests both on the live PHY.
    config = capture.configuration(
        rate=60_000_000, bandwidth=SECOND_XYZ_RF_BANDWIDTH_HZ, gain_db=30
    )
    if config["serial"] != bench.SERIAL or config["uri"] != f"ip:{bench.HOST}":
        raise ValueError("v0.65 capture and station ledger identify different radios")
    if config["samples_per_frame"] != 1_500_000 or config["bytes_per_complex"] != 4:
        raise ValueError("unexpected v0.65 refill geometry")
    return dict(
        config,
        requested_if_hz=requested_if_hz,
        rf_bandwidth_hz=rf_bandwidth_hz,
        window_ms=1000,
        refill_us=25_000,
        frames=41,
        science_frames=40,
        witness_frames=1,
        requested_dma_buffers=32,
        mode="direct",
        prbs=False,
        drop_backlog=False,
        ring_frames=0,
    )


def _runtime():
    from pluto_plus.hardware.preflight import verify_metadata_runtime
    from pluto_plus.radio_lock import acquire_radio_lock

    verify_metadata_runtime(3)
    import iio

    return iio, acquire_radio_lock


def _devices(context, config, record):
    caps = {
        key: context.attrs.get(key)
        for key in (
            "hw_serial",
            "fw_version",
            "iio,buffer-counter-metadata",
            "iio,buffer-direct-async-exact-kernel-queue",
        )
    }
    record["capabilities"] = caps
    if (caps["hw_serial"], caps["fw_version"]) != (config["serial"], FIRMWARE):
        raise RuntimeError("direct-async radio identity or firmware mismatch")
    if any(caps[k] != "1" for k in caps if k.startswith("iio,")):
        raise RuntimeError("radio lacks counter metadata or exact kernel queue admission")
    phy = context.find_device("ad9361-phy")
    adc = context.find_device("cf-ad9361-lpc")
    if phy is None or adc is None:
        raise RuntimeError("missing physical radio PHY or ADC")
    scan = sorted(
        (ch for ch in adc.channels if ch.scan_element and not ch.output), key=lambda c: c.id
    )
    if [ch.id for ch in scan] != ["voltage0", "voltage1"]:
        raise RuntimeError("expected physical 1R1T RX0 I/Q")
    return (
        phy,
        adc,
        phy.find_channel("voltage0", False),
        phy.find_channel("altvoltage0", True),
        scan,
    )


def _configure(devices, config):
    _, adc, rx, lo, scan = devices
    rx.attrs["filter_fir_en"].value = "0"
    rx.attrs["sampling_frequency"].value = str(config["sample_rate_hz"])
    scan[0].attrs["sampling_frequency"].value = str(config["sample_rate_hz"])
    rx.attrs["rf_bandwidth"].value = str(config["rf_bandwidth_hz"])
    lo.attrs["frequency"].value = str(config["requested_if_hz"])
    rx.attrs["gain_control_mode"].value = config["gain_mode"]
    rx.attrs["hardwaregain"].value = str(config["manual_gain_db"])
    for ch in scan:
        ch.enabled = True
    adc.set_kernel_buffers_count(config["requested_dma_buffers"])
    if int(adc.kernel_buffers_count) != config["requested_dma_buffers"]:
        raise RuntimeError("requested kernel DMA queue depth did not read back")


def _read(iio, adc, config, storage, metadata, times, record, bracket):
    samples = config["samples_per_frame"]
    frame_bytes = samples * config["bytes_per_complex"]
    dest = ctypes.addressof(ctypes.c_char.from_buffer(storage))
    request = REQUEST.pack(0x43465053, 1, 32, 7, 3, config["sample_rate_hz"], samples, 0, 0)
    record["failure_stage"] = "open"
    bracket["before_arm_utc_ns"] = time.time_ns()
    record["arm_monotonic_ns"] = time.monotonic_ns()
    buf = iio.MetadataBuffer(
        adc,
        samples,
        request,
        metadata_capacity=80,
        direct_async_frames=config["frames"],
        drop_backlog_on_overrun=False,
    )
    try:
        record["open_returned_monotonic_ns"] = time.monotonic_ns()
        for index in range(config["frames"]):
            record["failure_stage"] = f"refill-{index}"
            raw = buf.refill()
            arrival = time.monotonic_ns()
            start = iio._buffer_start(buf._buffer)
            if not start or iio._buffer_end(buf._buffer) - start != frame_bytes or len(raw) != 80:
                raise ValueError("libiio returned a short CI16 or SPC1 record")
            ctypes.memmove(dest + index * frame_bytes, start, frame_bytes)
            metadata[80 * index : 80 * (index + 1)] = raw
            times.append((arrival, time.monotonic_ns()))
        record["failure_stage"] = "close-dma"
    finally:
        buf.close()
        record["buffer_closed_monotonic_ns"] = time.monotonic_ns()
        bracket["after_acquisition_close_utc_ns"] = time.time_ns()


def _acquire(iio, capture, config, storage, metadata, times, record, bracket):
    context = iio.Context(config["uri"])
    try:
        context.set_timeout(4500)
        devices = _devices(context, config, record)
        saved = capture.snapshot(*devices)
        record["before"] = saved
        try:
            record["failure_stage"] = "configure"
            _configure(devices, config)
            record["attestation"] = capture.attest(config, *devices)
            _read(iio, devices[1], config, storage, metadata, times, record, bracket)
            record["failure_stage"] = "post-capture-attestation"
            record["post_capture_attestation"] = capture.attest(config, *devices)
            record["failure_stage"] = "restore"
        finally:
            restoration = capture.restore(saved, *devices)
            record["restoration"] = restoration
            if not restoration or restoration.get("verified") is not True:
                record["failure_stage"] = "restore"
                raise RuntimeError("receiver restoration was not attested")
        record["failure_stage"] = "close-context"
    finally:
        context.close()
        record["context_closed_monotonic_ns"] = time.monotonic_ns()


def _persist(directory, bench, config, storage, metadata, times, record):
    frame_bytes = config["samples_per_frame"] * config["bytes_per_complex"]
    for index, (arrival, copied) in enumerate(times):
        iq = memoryview(storage)[index * frame_bytes : (index + 1) * frame_bytes]
        native = memoryview(metadata)[index * 80 : (index + 1) * 80]
        prefix = f"frame-{index:04d}"
        (directory / f"{prefix}.ci16").write_bytes(iq)
        (directory / f"{prefix}.metadata.bin").write_bytes(native)
        record["frames"].append(
            dict(
                returned_monotonic_ns=arrival,
                host_copy_finished_monotonic_ns=copied,
                iq_sha256=hashlib.sha256(iq).hexdigest(),
                metadata_sha256=hashlib.sha256(native).hexdigest(),
            )
        )
    bench.save(directory / "capture.json", record)


def record_direct(
    directory,
    ledger,
    bench,
    capture,
    guard_factory,
    *,
    requested_if_hz=XYZ_IF_HZ,
    rf_bandwidth_hz=SECOND_XYZ_RF_BANDWIDTH_HZ,
):
    """Acquire under the station lease. Keep partial failed attempts for inspection."""
    config = configuration(
        bench, capture, requested_if_hz=requested_if_hz, rf_bandwidth_hz=rf_bandwidth_hz
    )
    directory.mkdir(parents=True, exist_ok=False)
    record = dict(
        schema=CAPTURE_SCHEMA,
        configuration=config,
        budget_ledger=str(ledger),
        reserved_wall_seconds=GUARD_SECONDS,
        frames=[],
        error=None,
        errno=None,
        failure_stage="preflight",
        restoration=None,
    )
    times = []
    bracket = {}
    storage = metadata = None
    try:
        iio, serial_lock = _runtime()
        record["failure_stage"] = "preallocate"
        storage = bytearray(
            config["frames"] * config["samples_per_frame"] * config["bytes_per_complex"]
        )
        # Touch every IQ page before DMA, as in the qualified worker.
        ctypes.memset(ctypes.addressof(ctypes.c_char.from_buffer(storage)), 0, len(storage))
        metadata = bytearray(config["frames"] * 80)
        record["failure_stage"] = "station-lease"
        with guard_factory(ledger, seconds=GUARD_SECONDS), serial_lock(bench.SERIAL):
            record["failure_stage"] = "connect"
            _acquire(iio, capture, config, storage, metadata, times, record, bracket)
        record["failure_stage"] = None
    except BaseException as exc:
        record.update(error=repr(exc), errno=getattr(exc, "errno", None))
        raise
    finally:
        if record["error"] is not None:
            record["copied_refills"] = len(times)
        if (
            record.get("buffer_closed_monotonic_ns")
            and record.get("context_closed_monotonic_ns")
            and (record.get("restoration") or {}).get("verified") is True
        ):
            _persist(directory, bench, config, storage, metadata, times, record)
        else:
            # Preserve the failure diagnosis without hashing or publishing unsealed IQ.
            bench.save(directory / "capture.json", record)
    bracket["source_capture_sha256"] = hashlib.sha256(
        (directory / "capture.json").read_bytes()
    ).hexdigest()
    bench.save(directory / "host-utc-bracket.json", bracket)
    return record
