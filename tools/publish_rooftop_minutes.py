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
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path("/srv/bulk/leo/rooftop-minute")
MINUTE = re.compile(r"[0-9]{8}T[0-9]{6}Z(?:-0[123])?")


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


def analyze(source, output):
    script = Path(__file__).with_name("analyze_minute_burst.py")
    subprocess.run([sys.executable, str(script), str(source), "--output", str(output)], check=True)


def drain(root, *, limit=3, process=analyze, clock=time.time):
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
        # A report directory becomes visible only after the analyzer seals and renames it.
        complete = {p.name for p in reports.iterdir() if MINUTE.fullmatch(p.name) and p.is_dir()}
        queue = sorted(
            p
            for p in recordings.iterdir()
            if MINUTE.fullmatch(p.name)
            and p.name not in complete
            and p.is_dir()
            and not p.is_symlink()
        )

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

        jobs = []
        for source in queue:
            path = work / f"{source.name}.json"
            previous = json.loads(path.read_bytes()) if path.is_file() else {}
            if clock() < previous.get("retry_after_s", 0):
                continue
            jobs.append((source, previous))
            if len(jobs) >= limit:
                break
        with ThreadPoolExecutor(max_workers=min(3, limit)) as workers:
            results.extend(workers.map(run_one, jobs))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--limit", type=int, default=3)
    args = parser.parse_args()
    for identifier, status in drain(args.root, limit=args.limit):
        print(identifier, status, flush=True)
