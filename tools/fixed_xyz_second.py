"""Station adapter for the opt-in 60 MS/s, one-second channel 2 XYZ acquisition."""

import argparse
import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from leo.contracts.starlink_frequency import SECOND_XYZ_RF_BANDWIDTH_HZ
from tools.record_rooftop_minute import REPO, trial

# isort: split
from tools import rooftop_fleet_context as fleet
from tools.rooftop_direct1000 import CAPTURE_SCHEMA, GUARD_SECONDS, XYZ_IF_HZ, record_direct
from tools.rooftop_profile400 import HOST_HASHES, RestoredOverflow
from tools.run_satellite_id_scan import RESERVE, write_json
from tools.verify_rooftop_second import RECEIVERS, verify

STATIONS = {"development": "192.168.1.15", "rooftop": trial.roof.HOST}
DIRECT_TOOLS = Path("/opt/leo-rooftop-minute/current/v065-direct")
DIRECT_BENCH_HASH = "6bb522a66fc39036a44953e2914313720f375132990e051fc44e04b7a678f1c4"
FLEET_HELPER = "/opt/leo-rooftop-minute/current/tools/rooftop_fleet_context.py"


def load_station(scripts, station):
    scripts = scripts.resolve()
    names = ("bench", "verify", "capture", "rooftop_slot")
    for name in names:
        expected = DIRECT_BENCH_HASH if name == "bench" else HOST_HASHES[name]
        if hashlib.sha256((scripts / f"{name}.py").read_bytes()).hexdigest() != expected:
            raise ValueError(f"Unexpected one-second profile helper: {name}")
    host = STATIONS[station]
    return trial.roof.bind_station_modules(scripts, names, host, RECEIVERS[f"ip:{host}"])


def _restored_overflow(directory, serial):
    """Read the native dismissal evidence for an open or refill overflow."""
    try:
        manifest = json.loads((directory / "capture.json").read_bytes())
    except FileNotFoundError:
        return None
    stage = manifest.get("failure_stage") or ""
    restore = manifest.get("restoration") or {}
    if (
        manifest.get("schema") == CAPTURE_SCHEMA
        and (manifest.get("configuration") or {}).get("serial") == serial
        and manifest.get("errno") == errno.EOVERFLOW
        and (stage == "open" or stage.startswith("refill-"))
        and (stage == "open" or manifest.get("buffer_closed_monotonic_ns"))
        and manifest.get("context_closed_monotonic_ns")
        and restore.get("verified") is True
        and restore.get("expected")
        and restore["expected"] == restore.get("observed")
        and not (directory / "verified.json").exists()
    ):
        return manifest
    return None


def _verify_and_save(directory, serial):
    proof = verify(directory, expected_serial=serial)
    write_json(directory / "verified.json", proof)
    return proof


def record_scheduled(
    directory,
    ledger,
    bench,
    capture,
    guard,
    *,
    mode,
    channel,
    requested_if_hz=XYZ_IF_HZ,
    rf_bandwidth_hz=SECOND_XYZ_RF_BANDWIDTH_HZ,
):
    """Acquire one independent XYZ window while the scheduler holds the station lease."""
    if (mode, channel, bench.SERIAL) != ("manual", 2, trial.roof.SERIAL):
        raise ValueError("one-second rooftop windows require channel 2 XYZ at manual gain")
    try:
        record_direct(
            directory,
            ledger,
            bench,
            capture,
            guard,
            requested_if_hz=requested_if_hz,
            rf_bandwidth_hz=rf_bandwidth_hz,
        )
    except OSError as exc:
        if exc.errno == errno.EOVERFLOW and _restored_overflow(directory, bench.SERIAL):
            raise RestoredOverflow(exc.errno, exc.strerror) from exc
        raise
    return _verify_and_save(directory, bench.SERIAL)


def _attempt(directory, ledger, station, scripts, bench, slot):
    command = [
        sys.executable,
        "-B",
        "-m",
        "tools.fixed_xyz_second",
        str(directory),
        "--ledger",
        str(ledger),
        "--station",
        station,
        "--host-tools",
        str(scripts),
    ]
    try:
        slot.run_in_slot(
            command,
            ledger=ledger,
            rf_seconds=GUARD_SECONDS,
            cwd=REPO,
            ready_seconds=22,
            cleanup_seconds=7,
            wait_seconds=160,
        )
    except slot.NoSlot:
        return {"outcome": "no_slot", "armed": False}
    except subprocess.CalledProcessError as exc:
        capture = _restored_overflow(directory, bench.SERIAL)
        if capture:
            return {
                "outcome": "restored_overflow",
                "error": capture.get("error"),
                "failure_stage": capture.get("failure_stage"),
                "returncode": exc.returncode,
            }
        raise
    # The supervisor has released both the radio and station lock before disk replay.
    proof = _verify_and_save(directory, bench.SERIAL)
    fields = (
        "stream_id",
        "actual_if_hz",
        "hardware_gain_db",
        "first_sample_sequence",
        "end_sample_sequence",
        "samples_per_rx",
        "missing_samples",
        "clipped_samples",
        "arm_to_dma_close_seconds",
        "arm_to_context_closed_seconds",
    )
    return {"outcome": "verified", "armed": True, **{key: proof[key] for key in fields}}


def prepare_fleet_context(recording):
    receipt = json.loads((recording / "verified.json").read_bytes())
    request = fleet.capture_request(recording, receipt["source_capture_sha256"])
    if "before_arm_utc_ns" not in request:
        return fleet.unavailable(request, "missing_capture_time_bracket")
    if (recording / fleet.NAME).exists():
        previous = fleet.read(recording, receipt["source_capture_sha256"])
        if previous["envelope"]["status"] == "available":
            return previous
    if os.access(fleet.ARCHIVE / "archive" / "space-track", os.R_OK | os.X_OK):
        document = fleet.compute(request)
    else:
        reply = subprocess.run(
            ["/usr/bin/sudo", "-n", "-u", "leo", "--", FLEET_HELPER],
            input=json.dumps(request).encode(),
            stdout=subprocess.PIPE,
            check=True,
            cwd="/",
            env={"PATH": "/usr/bin:/bin"},
            timeout=60,
        )
        document = json.loads(reply.stdout)
    fleet.validate(document, request)
    write_json(recording / fleet.NAME, document)
    return document


def _decode(recording, output, station):
    if station == "rooftop":
        prepare_fleet_context(recording)
    command = [
        sys.executable,
        "-B",
        "-m",
        "tools.analyze_minute_burst",
        str(recording),
        "--output",
        str(output),
    ]
    if station == "development":
        command.append("--allow-development-radio")
    env = dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    subprocess.run(command, cwd=REPO, env=env, check=True)


def collect(
    directory, *, station="development", windows=1, max_attempts=2, host_tools=DIRECT_TOOLS
):
    if not 1 <= windows <= 4 or not 1 <= max_attempts <= 3:
        raise ValueError("Select 1–4 windows and 1–3 attempts per window")
    directory = directory.resolve()
    if directory.is_relative_to("/mnt/qnap01"):
        raise ValueError("QNAP recordings are read-only")
    if directory.is_relative_to("/srv/bulk") and not Path("/srv/bulk").is_mount():
        raise ValueError("Bulk storage is not mounted")
    scripts = host_tools.resolve()
    bench, _, _, slot = load_station(scripts, station)
    directory.mkdir(exist_ok=False)
    ledger = directory / "budget.json"
    journal = dict(
        schema="leo.fixed-xyz-second-run/v1",
        station=station,
        serial=bench.SERIAL,
        requested_if_hz=XYZ_IF_HZ,
        requested_windows=windows,
        attempts=[],
        analyses=[],
        status="initializing",
    )
    report = directory / "run.json"
    write_json(report, journal)
    ready = []
    try:
        bench.initialize(ledger)
        try:
            deadline = time.monotonic() + 30 * 60
            for window in range(1, windows + 1):
                for number in range(1, max_attempts + 1):
                    if time.monotonic() + 200 >= deadline:
                        raise TimeoutError(
                            "Insufficient time for another slot and receiver cleanup"
                        )
                    if shutil.disk_usage(directory).free < RESERVE + 246_000_000:
                        raise OSError("Insufficient space for recording and station reserve")
                    name = f"attempt-{len(journal['attempts']) + 1:03d}"
                    row = dict(
                        window=window,
                        try_number=number,
                        directory=name,
                        requested_utc_ns=time.time_ns(),
                        outcome="requested",
                    )
                    journal["attempts"].append(row)
                    journal["status"] = "capturing"
                    write_json(report, journal)
                    try:
                        row.update(
                            _attempt(directory / name, ledger, station, scripts, bench, slot)
                        )
                    except BaseException as exc:
                        row.update(outcome="error", error=repr(exc))
                        raise
                    finally:
                        row["finished_utc_ns"] = time.time_ns()
                        write_json(report, journal)
                    if row["outcome"] == "verified":
                        ready.append(name)
                        break
        finally:
            with bench.ledger_lock(ledger):
                budget = json.loads(ledger.read_bytes())
                budget["closed_utc"] = bench.utc()
                bench.save(ledger, budget)
        journal["status"] = "analyzing"
        write_json(report, journal)
        for name in ready:
            output = directory / f"{name}-analysis"
            _decode(directory / name, output, station)
            journal["analyses"].append(
                {"recording": name, "summary": f"{output.name}/summary.json"}
            )
            write_json(report, journal)
        journal["status"] = "complete" if len(ready) == windows else "partial"
        return journal
    except BaseException as exc:
        journal.update(status="failed", error=repr(exc))
        raise
    finally:
        write_json(report, journal)


def main():
    """Private worker. The scanner's fixed-xyz-1s command owns the station lease."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--ledger", type=Path, required=True)
    p.add_argument("--station", choices=STATIONS, required=True)
    p.add_argument("--host-tools", type=Path, required=True)
    args = p.parse_args()
    bench, _, capture, slot = load_station(args.host_tools, args.station)
    record_direct(args.directory, args.ledger, bench, capture, slot.child_guard)


if __name__ == "__main__":
    main()
