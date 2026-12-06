"""Collect one balanced rooftop scan and atomically publish it on the bulk volume."""

import argparse
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from leo.storage.fast_scan import immutable_bytes
from tools.run_satellite_id_scan import write_json

STATE = Path("/var/lib/leo-adaptive-id")
BULK = Path("/srv/bulk")
HEADROOM = 1024**3  # A dual-receiver sixteen-pair run needs 512 MB including witnesses.


def fsync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def matches(source, target):
    if (
        target.is_symlink()
        or not target.is_file()
        or source.stat().st_size != target.stat().st_size
    ):
        return False
    with source.open("rb") as first, target.open("rb") as second:
        return (
            hashlib.file_digest(first, "sha256").digest()
            == hashlib.file_digest(second, "sha256").digest()
        )


def copy_file(source, target):
    if target.exists() and matches(source, target):
        return
    # This directory stays invisible to the index until every file verifies.
    shutil.copyfile(source, target, follow_symlinks=False)
    if not matches(source, target):
        raise OSError(f"adaptiveID archive verification failed for {source.name}")


def archive(scan, destination):
    files = sorted(scan.iterdir())
    if not all(f.is_file() and not f.is_symlink() for f in files):
        raise ValueError(f"unexpected entry in the adaptiveID spool: {scan.name}")
    expected = {f.name for f in files}
    if not {"run.json", "report.json", "timeline.png", "yield.png"} <= expected:
        raise ValueError(f"incomplete adaptiveID publication: {scan.name}")
    final = destination / scan.name
    if final.exists():
        if (
            final.is_symlink()
            or {p.name for p in final.iterdir()} != expected
            or not all(matches(f, final / f.name) for f in files)
        ):
            raise FileExistsError(f"published adaptiveID archive differs: {scan.name}")
    else:
        partial = destination / (".incoming-" + scan.name)
        partial.mkdir(exist_ok=True)
        if partial.is_symlink() or any(
            p.is_symlink() or p.name not in expected for p in partial.iterdir()
        ):
            raise ValueError(f"unexpected files in incoming archive: {scan.name}")
        with ThreadPoolExecutor(max_workers=4) as workers:
            list(workers.map(lambda f: copy_file(f, partial / f.name), files))
        # One mount-wide data barrier amortizes the bulk array's flush latency
        # across all paired IQ files, receipts, and plots in this run.
        subprocess.run(["sync", "-f", "--", str(partial)], check=True)
        partial.rename(final)
    fsync_directory(destination)


def seal_interrupted(scan, state):
    path = scan / "run.json"
    original = path.read_bytes()
    run = json.loads(original)
    if run["run_id"] != scan.name or run["schema"] not in {
        "leo.adaptive-id-scan/v1",
        "leo.adaptive-id-scan/v2",
    }:
        raise ValueError(f"unrecognized capture manifest {scan.name}")
    if run["status"] in {"starting", "running"}:
        # Only the lock owner may recover its private spool after a process exit.
        immutable_bytes(scan / "interrupted-run.json", original)
        for pair in run["pairs"]:
            if pair["status"] == "capturing":
                pair["status"] = "incomplete"
        run.update(
            status="failed", error="capture process exited before publishing a terminal manifest"
        )
        write_json(path, run)
    restoration = run.get("restoration") or {}
    if (scan / "interrupted-run.json").exists() or (
        not restoration.get("verified")
        and (
            run["pairs"]
            or restoration.get("verified") is False
            or "restor" in run.get("error", "").lower()
        )
    ):
        immutable_bytes(
            state / "radio-review" / (scan.name + ".json"),
            json.dumps(
                {
                    "run_id": scan.name,
                    "error": run.get("error"),
                    "restoration": restoration,
                },
                sort_keys=True,
            ).encode(),
        )


def drain(pending, retired, destination, publish):
    for scan in sorted(pending.iterdir()):
        if scan.is_symlink() or not scan.is_dir() or not scan.name.startswith("adaptive-id-"):
            raise ValueError(f"unexpected adaptiveID spool entry: {scan.name}")
        seal_interrupted(scan, pending.parent)
        publish_started = time.monotonic()
        report = publish(scan)
        publish_seconds = time.monotonic() - publish_started
        archive(scan, destination)
        # A crash during local reclamation must never leave a half-deleted pending run.
        moved = retired / scan.name
        scan.rename(moved)
        fsync_directory(pending)
        fsync_directory(retired)
        shutil.rmtree(moved)
        event = {"archived_run": scan.name, "destination": str(destination / scan.name)}
        if report and report.get("algorithm") in ("ADAPTID01", "ADAPTID02"):
            algorithm = report["algorithm"]
            event.update(
                algorithm=algorithm,
                publish_seconds=round(publish_seconds, 3),
                scored_visits=report[algorithm.lower()]["scored_visits"],
                measured_frames=report["totals"]["measured_frames"],
                decoded_visits=report["totals"]["decoded_visits"],
            )
        print(json.dumps(event), flush=True)


def record(pending):
    from tools.record_adaptive_id import main

    main(
        [
            "capture",
            "--root",
            str(pending),
            "--host",
            "192.168.1.20",
            "--bank",
            "1-4",
            "--receivers",
            "both",
            "--edge",
            "lower",
            "--selection",
            "balanced",
            "--pairs",
            "16",
            "--seconds",
            "120",
            "--edge-ms",
            "120",
            "--id-ms",
            "240",
            "--gain-db",
            "32",
        ]
    )


def cycle(state, bulk, *, record_scan, publish, check_mount=os.path.ismount, drain_only=False):
    if not check_mount(bulk):
        raise OSError(f"bulk volume is not mounted: {bulk}")
    state.mkdir(parents=True, exist_ok=True)
    with (state / "cycle.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pending, retired = state / "pending", state / "archived"
        destination = bulk / "leo" / "rooftop-minute" / "adaptive-id"
        for directory in (pending, retired, destination):
            directory.mkdir(parents=True, exist_ok=True)
        # A previous cycle already verified and renamed every item moved here.
        for item in retired.iterdir():
            if (
                item.is_symlink()
                or not item.is_dir()
                or not (destination / item.name / "report.json").is_file()
            ):
                raise ValueError(f"could not confirm retired archive: {item.name}")
            shutil.rmtree(item)
        drain(pending, retired, destination, publish)
        if drain_only:
            return
        holds = sorted((state / "radio-review").glob("*.json"))
        if holds:
            raise RuntimeError(
                f"receiver restoration was not verified; inspect .20 and clear {holds[0]}"
            )
        if (
            not check_mount(bulk)
            or min(shutil.disk_usage(p).free for p in (pending, destination)) < HEADROOM
        ):
            raise OSError(
                "adaptiveID requires a mounted bulk volume and 1 GiB free in both volumes"
            )
        try:
            record_scan(pending)
        finally:
            if not check_mount(bulk):
                raise OSError("bulk mount disappeared; adaptiveID run retained locally")
            drain(pending, retired, destination, publish)


def main():
    from tools.publish_adaptive_id import publish

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--drain-only", action="store_true", help="archive pending captures without using the radio"
    )
    args = parser.parse_args()
    cycle(STATE, BULK, record_scan=record, publish=publish, drain_only=args.drain_only)


if __name__ == "__main__":
    main()
