"""Capture a bounded native ADAPTID04 run into its own NVMe spool directory."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from threading import Event

from leo.acquisition.adaptid04 import (
    HOST,
    SERIAL,
    capture_plan,
    exact_radio_factory,
    preparation_receipt,
)
from leo.acquisition.continuous_window_ppu import PpuContinuousWindowSource
from leo.contracts.continuous_window import ContinuousRunCheckpointV1
from leo.contracts.digests import canonical_digest
from leo.scanner.continuous_recording import run_continuous_recording
from leo.scanner.short_window_recording import json_metadata
from leo.storage.continuous_window import ContinuousWindowWriter, run_path, write_checkpoint
from tools.run_satellite_id_scan import RADIO_LOCK, lock, write_json

SCAN_ID = re.compile(r"adaptive-id-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}")
NVME = Path("/srv/postgres-nvme")


@contextmanager
def stopping_on_signal(stop):
    previous = {}
    try:
        for sig in (signal.SIGTERM, signal.SIGINT):
            previous[sig] = signal.signal(sig, lambda *_: stop.set())
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def verify_completion(result, writer, config):
    if result.fault:
        raise RuntimeError(result.fault)
    terminal, restoration = result.terminal, result.restoration
    if (
        terminal is None
        or terminal.error
        or terminal.state.name != "COMPLETED"
        or terminal.skipped
        or terminal.invalid
        or terminal.cancelled
    ):
        raise ValueError("missing, faulted or incomplete native device terminal")
    count = terminal.planned
    if (
        count < len(config.targets)
        or any(
            other != count
            for other in (
                terminal.delivered,
                result.captured_windows,
                result.accepted_windows,
                result.written_windows,
                writer.durable_windows,
            )
        )
        or terminal.iq_bytes != count * config.window_bytes
    ):
        raise ValueError("native device terminal, IQ bytes and durable window counts disagree")
    if (
        restoration is None
        or not restoration.fastlock_inactive
        or restoration.expected_kernel_buffers != restoration.observed_kernel_buffers
    ):
        raise ValueError("host radio restoration lacks a valid attestation")


def capture(root: Path, scan_id: str, seconds: int = 300) -> Path:
    from pluto_plus.radio_lock import acquire_radio_lock

    if not SCAN_ID.fullmatch(scan_id) or not 1 <= seconds <= 300:
        raise ValueError("ADAPTID04 requires an adaptive-ID scan identifier and 1–300 seconds")
    root = Path(root).resolve()
    if root.is_relative_to(NVME) and not NVME.is_mount():
        raise RuntimeError("station NVMe volume is not mounted")
    config, slots = capture_plan()
    # Even at the minimum transition time each valid 20 ms window needs another
    # 20 ms guard. Leave a full uncompressed segment in reserve for writer rotation.
    max_windows = seconds * 1000 // (config.window_ms + config.transition_budget_ms) + 1
    if shutil.disk_usage(root).free < max_windows * config.window_bytes + config.reserve_bytes:
        raise OSError("insufficient staging space for the bounded uncompressed scan")
    folder = run_path(root, scan_id)
    folder.mkdir()
    configuration = json_metadata(asdict(config))
    checkpoint = ContinuousRunCheckpointV1(
        run_id=scan_id,
        host=HOST,
        serial=SERIAL,
        process_id=os.getpid(),
        configuration=configuration,
        configuration_sha256=canonical_digest(configuration),
        state="starting",
        updated_utc_ns=time.time_ns(),
    )
    write_checkpoint(folder, checkpoint)
    stop = Event()
    try:
        write_json(
            folder / "target-table.json",
            {
                "algorithm": "ADAPTID04",
                "role_by_slot": slots,
                "seconds_requested": seconds,
            },
        )
        writer = ContinuousWindowWriter(
            folder,
            scan_id,
            config,
            radio={
                "host": HOST,
                "serial": SERIAL,
                "provider": "ppu-continuous-v5",
                "physical_lnb_control_changed": False,
            },
        )

        def preparation(prep):
            write_json(folder / "radio-preparation.json", preparation_receipt(prep, config))

        source = PpuContinuousWindowSource(
            HOST,
            expected_serial=SERIAL,
            radio_factory=exact_radio_factory,
            before_start_hook=preparation,
        )

        def progress(event):
            nonlocal checkpoint
            if event["state"] == "running":
                checkpoint = checkpoint.model_copy(
                    update={
                        "state": "running",
                        "device_session": event["device_session"],
                        "generation": event["generation"],
                        "updated_utc_ns": time.time_ns(),
                    }
                )
                write_checkpoint(folder, checkpoint)

        with stopping_on_signal(stop), lock(RADIO_LOCK, wait=False), acquire_radio_lock(SERIAL):
            # Preparation may change the receiver before the prepared-profile hook runs.
            # A durable boundary distinguishes that case from failure to acquire either lock.
            write_json(
                folder / "radio-attempt.json",
                {
                    "serial": SERIAL,
                    "host": HOST,
                    "before_preparation_utc_ns": time.time_ns(),
                },
            )
            result = run_continuous_recording(
                source,
                config,
                writer,
                stop=stop,
                stop_after_seconds=seconds,
                queue_windows=1024,
                queue_bytes=409_600_000,
                shutdown_timeout_seconds=60,
                on_progress=progress,
            )
        checkpoint = checkpoint.model_copy(
            update={
                "captured_windows": result.captured_windows,
                "durable_windows": writer.durable_windows,
                "sealed_segments": writer.segment_index,
                "latest_segment_id": writer.latest_segment_id,
                "device_terminal": json_metadata(asdict(result.terminal))
                if result.terminal
                else None,
                "host_restoration": (
                    json_metadata(asdict(result.restoration)) if result.restoration else None
                ),
            }
        )
        verify_completion(result, writer, config)
        if stop.is_set():
            raise InterruptedError("ADAPTID04 received a termination request during capture")
        write_checkpoint(
            folder,
            checkpoint.model_copy(
                update={
                    "state": "stopped",
                    "updated_utc_ns": time.time_ns(),
                }
            ),
        )
    except BaseException as exc:
        write_checkpoint(
            folder,
            checkpoint.model_copy(
                update={
                    "state": "failed",
                    "fault": f"{type(exc).__name__}: {exc}",
                    "updated_utc_ns": time.time_ns(),
                }
            ),
        )
        raise
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--scan-id", required=True)
    parser.add_argument("--seconds", type=int, default=300)
    args = parser.parse_args()
    print(capture(args.root, args.scan_id, args.seconds))
