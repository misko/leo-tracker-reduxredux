"""Run one bounded ADAPTID04 capture, replay it, then publish verified IQ and results."""

import argparse
import fcntl
import json
import os
import shutil
import subprocess
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from tools.publish_adaptid04 import publish
from tools.record_adaptid04 import NVME, SCAN_ID, capture
from tools.run_adaptive_id_cycle import BULK, STATE, copy_file, fsync_directory, matches
from tools.run_satellite_id_scan import write_json

SPOOL = NVME / "leo-adaptive-id04"
RESERVE = 13_000_000_000  # Uncompressed five-minute dual-RX IQ plus segment headroom.


def members(folder):
    files = []
    for p in folder.rglob("*"):
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise ValueError(f"unexpected archive member: {p}")
        if p.is_file():
            files.append(p.relative_to(folder))
    return set(files)


def archive_tree(scan, destination):
    final = destination / scan.name
    incoming = destination / (".incoming-" + scan.name)
    expected = members(scan)
    if not {Path("run.json"), Path("report.json")} <= expected:
        raise ValueError("missing terminal capture or report")
    if final.is_symlink() or incoming.is_symlink():
        raise ValueError("unexpected archive symlink")
    if final.exists():
        if members(final) != expected or not all(matches(scan / p, final / p) for p in expected):
            raise FileExistsError(f"existing native archive differs: {final}")
        return
    incoming.mkdir(exist_ok=True)
    if not members(incoming) <= expected:
        raise ValueError("incoming native archive has unexpected members")
    for rel in {p.parent for p in expected}:
        (incoming / rel).mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda p: copy_file(scan / p, incoming / p), sorted(expected)))
    subprocess.run(["sync", "-f", "--", str(incoming)], check=True)
    incoming.rename(final)
    fsync_directory(destination)


def drain(pending, retired, destination, state, replay):
    for scan in sorted(pending.iterdir()):
        if not SCAN_ID.fullmatch(scan.name) or scan.is_symlink() or not scan.is_dir():
            raise ValueError(f"unexpected pending scan: {scan}")
        path = scan / "run.json"
        manifest = json.loads(path.read_bytes())
        if manifest["run_id"] != scan.name or manifest["kind"] != "continuous_short_window_run":
            raise ValueError(f"unexpected native checkpoint: {scan}")
        interrupted = manifest["state"] not in ("stopped", "failed")
        if interrupted:
            recovery = scan / "interrupted-run.json"
            if not recovery.exists():
                write_json(recovery, manifest)
            manifest.update(state="failed", fault="Recorder exited before sealing its terminal.")
            write_json(path, manifest)
        if manifest["state"] == "failed":
            restore = manifest.get("host_restoration") or {}
            # A lock conflict or preflight failure before preparation never acquired the radio.
            if (
                interrupted
                or (scan / "interrupted-run.json").exists()
                or (scan / "radio-attempt.json").exists()
                or (scan / "radio-preparation.json").exists()
            ) and not (
                restore.get("fastlock_inactive")
                and restore.get("expected")
                and restore.get("observed")
                and restore.get("expected_kernel_buffers") == restore.get("observed_kernel_buffers")
            ):
                review = state / "radio-review"
                review.mkdir(exist_ok=True)
                write_json(
                    review / (scan.name + ".json"), dict(run_id=scan.name, fault=manifest["fault"])
                )
        report = replay(scan)
        archive_tree(scan, destination)
        moved = retired / scan.name
        scan.rename(moved)
        fsync_directory(pending)
        fsync_directory(retired)
        shutil.rmtree(moved)
        print(
            json.dumps(
                dict(
                    archived_run=scan.name,
                    algorithm=report["algorithm"],
                    status=report["status"],
                    totals=report["totals"],
                    destination=str(destination / scan.name),
                )
            ),
            flush=True,
        )


def require_volumes():
    if not all(os.path.ismount(p) for p in (BULK, NVME)):
        raise OSError("native Fastscan requires both station volumes mounted")


def cycle(
    spool,
    destination,
    state,
    *,
    record=capture,
    replay=publish,
    drain_only=False,
    check_volumes=require_volumes,
):
    check_volumes()
    state.mkdir(parents=True, exist_ok=True)
    with (state / "cycle.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pending, retired = spool / "pending", spool / "archived"
        for d in (pending, retired, destination):
            d.mkdir(parents=True, exist_ok=True)
        for d in retired.iterdir():
            if (
                d.is_symlink()
                or not SCAN_ID.fullmatch(d.name)
                or not (destination / d.name / "report.json").is_file()
            ):
                raise ValueError("cannot reclaim unverified native recording")
            shutil.rmtree(d)
        drain(pending, retired, destination, state, replay)
        if drain_only:
            return
        if any((state / "radio-review").glob("*.json")):
            raise RuntimeError("inspect outstanding rooftop receiver restoration before arming")
        if min(shutil.disk_usage(d).free for d in (spool, destination)) < RESERVE:
            raise OSError("insufficient NVMe or bulk headroom for the next five-minute scan")
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        try:
            record(pending, f"adaptive-id-{stamp}-{uuid.uuid4().hex[:8]}", seconds=300)
        finally:
            check_volumes()
            drain(pending, retired, destination, state, replay)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--drain-only", action="store_true")
    args = parser.parse_args()
    cycle(SPOOL, BULK / "leo/rooftop-minute/adaptive-id", STATE, drain_only=args.drain_only)


if __name__ == "__main__":
    main()
