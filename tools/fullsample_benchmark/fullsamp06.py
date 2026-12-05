"""Replay the FULLSAMP06 candidate on an exported FULLSAMP05 native clock."""

import argparse
import hashlib
import io
import json
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import numpy as np

from tools.rooftop_burst_replay import fullsamp06


def replay(
    path, *, seeds=None, seed_sha256=None, profile=fullsamp06.RECOMMENDED, bounded_reader=None
):
    if (seeds is None) != (seed_sha256 is None):
        raise ValueError("Supply the cached seed file and its expected SHA-256 together")
    raw = path.read_bytes()
    input_hash = hashlib.sha256(raw).hexdigest()
    with ExitStack() as stack:
        native = stack.enter_context(np.load(io.BytesIO(raw), allow_pickle=False))
        bounded = native.get("bounded_secondary")
        bounded_sha = None
        if bounded_reader is not None:
            reader_bytes = bounded_reader.read_bytes()
            bounded_sha = hashlib.sha256(reader_bytes).hexdigest()
            reader = stack.enter_context(np.load(io.BytesIO(reader_bytes), allow_pickle=False))
            if str(reader["native_sha256"]) != input_hash or any(
                not np.array_equal(native[key], reader[key])
                for key in ("slot", "counter8", "fold", "time_s")
            ):
                raise ValueError("Bounded reader belongs to a different native clock")
            bounded = reader["sss_bounded"]
        cached = None
        if seeds is not None:
            seed_bytes = seeds.read_bytes()
            if hashlib.sha256(seed_bytes).hexdigest() != seed_sha256:
                raise ValueError("Frozen joint seed SHA-256 mismatch")
            cached = stack.enter_context(np.load(io.BytesIO(seed_bytes), allow_pickle=False))
            if str(cached["data_hash"]) != input_hash:
                raise ValueError("Frozen joint seed belongs to a different native input")
        result = fullsamp06.analyze_clock(
            str(native["recording"]),
            int(native["clock"]),
            *(native[key] for key in ("slot", "counter8", "time_s", "fold", "soft")),
            seeds=cached,
            profile=profile,
            bounded_secondary=bounded,
        )
        result.update(
            native_sha256=input_hash,
            seed_cache_sha256=seed_sha256,
            source_manifest_sha256=str(native["source_manifest_sha256"]),
            source_report_seal_sha256=str(native["seal_sha256"]),
        )
        if profile == fullsamp06.RECOMMENDED:
            result["bounded_reader_sha256"] = bounded_sha
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("native", type=Path, help="exported one-second D24 clock observations (NPZ)")
    p.add_argument("--seeds", type=Path, help="optional frozen per-fold joint-fit NPZ")
    p.add_argument(
        "--bounded-reader",
        type=Path,
        help="bounded SSS-17 measurements bound to the native clock, for older native exports",
    )
    p.add_argument("--seed-sha256", help="expected SHA-256 of the optional frozen seeds")
    p.add_argument(
        "--profile",
        choices=fullsamp06.PROFILES,
        default=fullsamp06.RECOMMENDED,
        help="candidate recipe (default: %(default)s)",
    )
    p.add_argument("--output", type=Path, required=True, help="candidate JSON output")
    args = p.parse_args()
    if args.output.resolve() in {
        path.resolve() for path in (args.native, args.seeds, args.bounded_reader) if path
    }:
        p.error("Output and input paths overlap")
    if args.output.resolve().is_relative_to("/mnt/qnap01"):
        p.error("Choose a local output directory")
    result = replay(
        args.native,
        seeds=args.seeds,
        seed_sha256=args.seed_sha256,
        profile=args.profile,
        bounded_reader=args.bounded_reader,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=args.output.parent, delete=False) as f:
        temporary = Path(f.name)
        try:
            json.dump(result, f, allow_nan=False, separators=(",", ":"))
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
            os.replace(temporary, args.output)
        finally:
            temporary.unlink(missing_ok=True)
    label = f"{result['recording']} clock {result['clock']}"
    if "trajectory" in result:
        selected = result["trajectory"]
        print(
            f"{label}: {selected['original_frames']} original, "
            f"{selected['fallback_frames']} symmetric fallback, "
            f"{selected['unavailable_frames']} unavailable"
        )
    else:
        print(f"{label}: {result['paired_held_frames']} held frames")


if __name__ == "__main__":
    main()
