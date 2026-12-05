"""Drain verified minute recordings into the WebUI report directory without opening the radio."""

import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path("/srv/bulk/leo/rooftop-minute")
MINUTE = re.compile(r"[0-9]{8}T[0-9]{6}Z(?:-0[123])?")


def unpublished_names(root):
    """Return archived observations awaiting an atomic report, including active work and retries."""

    def directories(folder):
        try:
            with os.scandir(root / folder) as entries:
                return {e.name for e in entries if e.is_dir(follow_symlinks=False)}
        except FileNotFoundError:
            return set()

    archived = directories("recordings")
    published = directories("reports")
    return sorted(name for name in archived - published if MINUTE.fullmatch(name))


def job_state(path):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        # A completed worker removes its transient state after the report goes live.
        return {}


@contextmanager
def analysis_lease(source, mode=fcntl.LOCK_EX):
    """Hold a process-lifetime lock on the archive directory without changing its contents."""
    fd = os.open(source, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, mode)
        yield
    finally:
        os.close(fd)


def analysis_running(source):
    try:
        with analysis_lease(source, fcntl.LOCK_SH | fcntl.LOCK_NB):
            return False
    except BlockingIOError:
        return True
    except OSError:
        return False  # If the lease cannot be checked, use the ordinary waiting deadline.


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as temp:
        try:
            json.dump(data, temp, allow_nan=False)
            temp.write("\n")
            temp.flush()
            os.fsync(temp.fileno())
            os.chmod(temp.name, 0o640)
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def analysis_timeout(source):
    try:
        receipt = json.loads((source / "verified.json").read_bytes())
    except (OSError, ValueError):
        return 900
    if (
        isinstance(receipt, dict)
        and receipt.get("schema") == "spf.fixed-direct-async-verification/v1"
        and receipt.get("verified") is True
        and isinstance(receipt.get("configuration"), dict)
        and receipt["configuration"].get("window_ms") == 1000
        and receipt.get("frames") == 40
        and receipt.get("acquired_frames") == 41
        and receipt.get("sample_rate_hz") == receipt.get("samples_per_rx") == 60_000_000
    ):
        return 3600
    return 900


def analyze(source, output):
    script = Path(__file__).with_name("analyze_minute_burst.py")
    subprocess.run(
        [
            sys.executable,
            str(script),
            str(source),
            "--output",
            str(output),
            "--station-root",
            str(source.parent.parent),
        ],
        check=True,
        timeout=analysis_timeout(source),
    )


def drain(
    root,
    *,
    limit=3,
    process=analyze,
    clock=time.time,
    replenish=False,
    poll_seconds=3,
    reconcile=None,
):
    """Rebuild queue membership from atomically archived captures and completed reports."""
    if limit < 1:
        raise ValueError("limit must be positive")
    work, reports, recordings = (root / name for name in ("work", "reports", "recordings"))
    for folder in (work, reports, recordings):
        folder.mkdir(parents=True, exist_ok=True)
    results = []
    with (work / ".analysis.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return results
        if reconcile:
            reconcile(root)

        def run_one(job):
            source, previous = job
            path = work / f"{source.name}.json"
            attempts = int(previous.get("attempts", 0)) + 1
            state = dict(
                id=source.name,
                status="analyzing",
                attempts=attempts,
                updated_utc=datetime.fromtimestamp(clock(), UTC).isoformat(),
            )
            save(path, state)
            try:
                with analysis_lease(source):
                    process(source, reports / source.name)
                    if not (reports / source.name / "summary.json").is_file():
                        raise RuntimeError("analyzer exited without publishing its summary")
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                state.update(
                    status="analysis_failed",
                    error=str(exc)[:1200],
                    updated_utc=datetime.fromtimestamp(clock(), UTC).isoformat(),
                    retry_after_s=clock() + min(3600, 30 * 2 ** min(attempts - 1, 7)),
                )
                save(path, state)
                print(f"{source.name} analysis failed: {exc}", file=sys.stderr, flush=True)
            else:
                path.unlink(missing_ok=True)
                state["status"] = "published"
            return source.name, state["status"]

        def ready(busy, count):
            for name in unpublished_names(root):
                if name in busy:
                    continue
                previous = job_state(work / f"{name}.json")
                if clock() >= previous.get("retry_after_s", 0):
                    yield recordings / name, previous
                    count -= 1
                    if not count:
                        break

        with ThreadPoolExecutor(max_workers=limit if replenish else min(3, limit)) as workers:
            if not replenish:
                done = list(workers.map(run_one, ready(set(), limit)))
                if reconcile:
                    reconcile(root)
                return done
            active = {}
            while True:
                if len(active) < limit:
                    for job in ready(set(active.values()), limit - len(active)):
                        active[workers.submit(run_one, job)] = job[0].name
                if not active:
                    return []
                # Poll for new archives while a slow clock occupies one worker.
                finished, _ = wait(
                    active,
                    timeout=poll_seconds if len(active) < limit else None,
                    return_when=FIRST_COMPLETED,
                )
                for future in finished:
                    active.pop(future)
                    print(*future.result(), flush=True)
                if finished and reconcile:
                    reconcile(root)


if __name__ == "__main__":
    from tools.backfill_rooftop_los import reconcile

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument(
        "--replenish",
        action="store_true",
        help="Refill available workers until the archive queue is empty",
    )
    args = parser.parse_args()
    for identifier, status in drain(
        args.root, limit=args.limit, replenish=args.replenish, reconcile=reconcile
    ):
        print(identifier, status, flush=True)
