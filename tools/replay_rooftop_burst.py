#!/usr/bin/env python3
"""Recover frame starts, decode ID/XYZ evidence and plot one verified rooftop IQ burst."""

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PRODUCTS = (
    "analysis.json",
    "frames.csv",
    "synchronization.png",
    "random-linear-fits.png",
    "payload.png",
    "summary.md",
)


def analyze(burst, staging, family_size, *, chronological=False):
    sys.path.insert(0, str(ROOT / "reports" / "2026_11_29_rooftop_id_200ms"))
    from compare_id import read_science

    from tools.rooftop_burst_replay.payload import analyze as decode_payload
    from tools.rooftop_burst_replay.render import render
    from tools.rooftop_burst_replay.sync import recover

    # Use the same manifest, continuity, witness and IQ digest checks as the recorder replay.
    pairs, source = read_science(burst)
    iq = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    sync = recover(iq, source, chronological=chronological)
    del iq
    payload = decode_payload(burst, pairs, source, sync["tracks"], family_size=family_size)
    record = dict(
        schema="leo.offline-rooftop-burst-replay/v1",
        source=source,
        coordinate_family_size=family_size,
        synchronization=sync,
        payload=payload,
    )
    with (staging / "analysis.json").open("w") as f:
        json.dump(record, f, sort_keys=True, allow_nan=False, separators=(",", ":"))
        f.write("\n")
    render(staging, source, sync, payload)


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def run(burst, output, family_size=24, *, chronological=False):
    """Build a complete directory, publish it atomically, or verify an identical earlier run."""
    burst, output = Path(burst).resolve(), Path(output).resolve()
    if output.is_relative_to(burst) or output.is_relative_to("/mnt/qnap01"):
        raise ValueError("choose a local output directory outside the read-only capture")
    if family_size <= 0:
        raise ValueError("the coordinate campaign size must be positive")
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix=".rooftop-replay-", dir=output.parent) as tmp:
        staging = Path(tmp) / "report"
        staging.mkdir()
        analyze(burst, staging, family_size, chronological=chronological)
        hashes = {
            name: digest(staging / name)
            for name in PRODUCTS
            if not (chronological and name == "random-linear-fits.png")
        }
        manifest = json.dumps(hashes, sort_keys=True, indent=2) + "\n"
        (staging / "sha256.json").write_text(manifest)
        try:
            staging.rename(output)
        except OSError:
            # Another replay may have completed while this process was computing.
            if not output.is_dir():
                raise
            if all((output / k).is_file() and digest(output / k) == v for k, v in hashes.items()):
                seal = output / "sha256.json"
                if seal.is_file() and seal.read_text() == manifest:
                    return "verified existing report"
            raise ValueError(
                f"{output} contains different or incomplete results; choose a new output directory"
            ) from None
    return "wrote report"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "burst", type=Path, help="directory containing capture.json and verified.json"
    )
    parser.add_argument("--output", type=Path, required=True, help="destination for this burst")
    parser.add_argument(
        "--holdout",
        choices=("random-linear", "chronological"),
        default="random-linear",
        help="use chronological quarters and constant carrier to reproduce historical reports",
    )
    parser.add_argument(
        "--family-size",
        type=int,
        default=24,
        help="number of recordings in the predeclared XYZ multiple-testing family (default 24)",
    )
    args = parser.parse_args()
    try:
        status = run(
            args.burst, args.output, args.family_size, chronological=args.holdout == "chronological"
        )
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Replay failed: {exc}\n")
    print(f"{status}: {args.output.resolve() / 'summary.md'}")


if __name__ == "__main__":
    # Replaying many short FFT/matrix windows is faster on one BLAS worker. Set before NumPy loads.
    for setting in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[setting] = "1"
    sys.path[:0] = [str(ROOT), str(ROOT / "src")]
    main()
