"""Run the production FULLSAMP07 trajectory search on a recorded D24 clock."""

import argparse
import hashlib
import io
import json
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import numpy as np

from tools.rooftop_burst_replay import fullsamp07, fullsamp07_production


def replay(native_path, bounded_reader=None, *, prefix_only=False):
    raw = native_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    with ExitStack() as files:
        native = files.enter_context(np.load(io.BytesIO(raw), allow_pickle=False))
        soft = native["soft"]
        if soft.shape != (len(native["slot"]), 2, 4, 3, 64):
            raise ValueError("Unexpected native clock measurement shape")
        sidecar_hash = None
        if bounded_reader is not None:
            sidecar = bounded_reader.read_bytes()
            sidecar_hash = hashlib.sha256(sidecar).hexdigest()
            reader = files.enter_context(np.load(io.BytesIO(sidecar), allow_pickle=False))
            keys = (
                "recording",
                "clock",
                "slot",
                "counter8",
                "time_s",
                "fold",
                "source_manifest_sha256",
                "seal_sha256",
            )
            if str(reader["native_sha256"]) != digest or any(
                not np.array_equal(native[key], reader[key]) for key in keys
            ):
                raise ValueError("Bounded reader belongs to a different native clock")
            secondary = reader["sss_bounded"]
        elif str(native.get("schema", "")) == fullsamp07.INPUT_SCHEMA:
            secondary = soft[:, 1]
        else:
            raise ValueError("Supply the all-placement bounded SSS-17 reader for this native clock")
        estimator = fullsamp07 if prefix_only else fullsamp07_production
        report = estimator.analyze_clock(
            str(native["recording"]),
            int(native["clock"]),
            *(native[key] for key in ("slot", "counter8", "time_s", "fold")),
            soft[:, 0],
            secondary,
        )
        report.update(native_sha256=digest, bounded_reader_sha256=sidecar_hash)
        for key in ("source_manifest_sha256", "seal_sha256"):
            if key in native:
                report[key] = str(native[key])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path, help="one clock of native RF evidence (NPZ)")
    parser.add_argument("--bounded-reader", type=Path, help="all-placement bounded reader sidecar")
    parser.add_argument("--output", required=True, type=Path, help="per-clock JSON report")
    parser.add_argument(
        "--prefix-only", action="store_true", help="replay the original symmetric prefix draft"
    )
    args = parser.parse_args()
    output = args.output.resolve()
    if output in {path.resolve() for path in (args.native, args.bounded_reader) if path}:
        parser.error("Output and input paths overlap")
    if output.is_relative_to("/mnt/qnap01"):
        parser.error("Choose a local output directory")
    report = replay(args.native, args.bounded_reader, prefix_only=args.prefix_only)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=output.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(report, handle, separators=(",", ":"), allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, output)
        finally:
            temporary.unlink(missing_ok=True)
    print(
        f"{report['recording']} clock {report['clock']} · {report['predicted_frames']} held frames"
    )


if __name__ == "__main__":
    main()
