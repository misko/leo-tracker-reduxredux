#!/usr/bin/env python3
"""Publish an independent ID and X report for one verified rooftop window."""

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
if __name__ == "__main__":
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    os.environ.setdefault("OMP_NUM_THREADS", "4")

from tools.rooftop_burst_replay import (  # noqa: E402
    minute_fields,
    minute_pyramid,
    minute_quality,
    stable_x,
    sync,
)
from tools.rooftop_burst_replay.payload import FractionalFields, fields, wide  # noqa: E402
from tools.rooftop_burst_replay.render import render_frequency_fits, render_sync  # noqa: E402


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write(path, obj):
    path.write_text(json.dumps(obj, allow_nan=False, sort_keys=True, indent=2) + "\n")


def stable_calls(window):
    calls = {}
    for method, arms in window["methods"].items():
        for row in arms["target"]:
            calls.setdefault(row["bit"], {}).setdefault(row["value"], []).append(method)
    return [
        dict(bit=bit, value=value, methods=methods)
        for bit, choices in sorted(calls.items(), reverse=True)
        if len(choices) == 1
        for value, methods in choices.items()
    ]


LABELS = {
    "quality.json": "Capture, RF, synchronization and payload quality metrics",
    "overview.png": "Frame synchronization and control placements",
    "random-linear-fits.png": "Random-frame and full-window frequency fits",
    "synchronization.json": "Timing, Doppler estimates and per-frame control scores",
    "stable-x.json": "Per-bit results for the target and matched control placements",
    "bits.png": "Measured ID and X signs with phase confidence",
    "consistency.png": "Agreement with bit calls learned outside each 50 ms quarter",
    "motion.png": "Agreement with held-quarter X motion prediction",
    "frames.csv": "Frame slots, gates, per-bit measurements and X amplitude ranks",
    "id.json": "Spacecraft number decisions on integer and refined starts",
    "fits.json": "X motion fits and held-quarter controls",
}


def analyze(burst, staging, pairs, source, receipt, gain_metrics):
    iq = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    measured = sync.recover(iq, source, diagnostics=True)
    acquisition = measured.pop("acquisition")
    tracks = measured["tracks"]
    render_sync(staging / "overview.png", source, measured)
    render_frequency_fits(staging / "random-linear-fits.png", source, measured)
    write(staging / "synchronization.json", {"source": source, "synchronization": measured})
    observations, clocks, id_reads = {}, [], []
    if tracks:
        reader = FractionalFields(iq, pairs, source, burst)
        narrow = wide.virtual_receiver(iq, source["center_hz"], wide.mr.RATE, wide.mr.SYNC_BW)
        for n, track in enumerate(tracks, start=1):
            data = minute_fields.read_track(reader, track, source["sample_rate_hz"])
            ident = minute_fields.number_decision(narrow, track)
            id_reads.append(ident)
            clock = minute_fields.track_products(staging, n, track, data, ident)
            clocks.append(clock)
            observations[str(n)] = data["times"][data["eligible"]], data["evidence"]
    stable = (
        stable_x.infer_windows(
            observations, stable_x.METHODS, dict.fromkeys(observations, source["manifest_sha256"])
        )
        if tracks
        else {}
    )
    for clock in clocks:
        clock["stable_bits"] = stable_calls(stable[str(clock["clock"])])
    cp = minute_quality.cp_quality(iq, sample_rate_hz=source["sample_rate_hz"])
    quality = minute_pyramid.build(
        receipt, {**measured, "acquisition": acquisition}, clocks, id_reads, cp, gain_metrics
    )
    write(staging / "quality.json", quality)
    write(
        staging / "stable-x.json",
        {
            "scope": "All searched clocks, bits, placements and estimators in this recording.",
            "clocks": stable,
        },
    )
    artifacts = []
    for path in sorted(staging.iterdir()):
        suffix = path.name.split("-", 2)[2] if path.name.startswith("clock-") else path.name
        artifacts.append(
            dict(
                name=path.name,
                label=LABELS[suffix],
                kind=path.suffix[1:],
                sha256=digest(path),
                byte_count=path.stat().st_size,
            )
        )
    return dict(
        schema="leo.rooftop-minute-analysis/v1",
        source=source,
        status="analyzed" if tracks else "no_clock",
        reason="Fractional timing and displaced controls evaluated."
        if tracks
        else "No periodic frame clock passed the acquisition checks.",
        clock_count=len(clocks),
        accepted_frames=sum(c["accepted_frames"] for c in clocks),
        eligible_frames=sum(c["eligible_frames"] for c in clocks),
        confirmed_ids=sorted({c["confirmed_id"] for c in clocks if c["confirmed_id"] is not None}),
        stable_x_bits=sum(len(c["stable_bits"]) for c in clocks),
        clocks=clocks,
        artifacts=artifacts,
    )


def verify_report(output, source):
    report = json.loads((output / "summary.json").read_bytes())
    seal = json.loads((output / "sha256.json").read_bytes())
    assets = {r["name"]: r for r in report["artifacts"]}
    if (
        report["source"] != source
        or report["schema"] != "leo.rooftop-minute-analysis/v1"
        or set(assets) | {"summary.json"} != set(seal)
        or set(seal) | {"sha256.json"} != {p.name for p in output.iterdir()}
        or any((output / k).is_symlink() or digest(output / k) != v for k, v in seal.items())
        or any(
            row["sha256"] != seal[name] or row["byte_count"] != (output / name).stat().st_size
            for name, row in assets.items()
        )
    ):
        raise ValueError("existing report differs from the verified recording or artifact seal")
    return report


def run(burst, output):
    burst, output = Path(burst).resolve(), Path(output).resolve()
    if (
        output.is_relative_to(burst)
        or burst.is_relative_to(output)
        or output.is_relative_to("/mnt/qnap01")
    ):
        raise ValueError("use a local report directory outside the recording")
    pairs, source = fields.read_science(burst)
    raw = (burst / "capture.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != source["manifest_sha256"]:
        raise ValueError("capture manifest changed during analysis")
    raw_receipt = (burst / "verified.json").read_bytes()
    if hashlib.sha256(raw_receipt).hexdigest() != source["verified_sha256"]:
        raise ValueError("recording verification receipt changed during analysis")
    receipt = json.loads(raw_receipt)
    gain_metrics = minute_pyramid.verified_gain_metrics(json.loads(raw), receipt)
    if output.exists():
        return verify_report(output, source)
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix=".minute-analysis-", dir=output.parent) as tmp:
        staging = Path(tmp) / "report"
        staging.mkdir()
        report = analyze(burst, staging, pairs, source, receipt, gain_metrics)
        write(staging / "summary.json", report)
        write(staging / "sha256.json", {p.name: digest(p) for p in staging.iterdir()})
        try:
            staging.rename(output)
        except OSError:
            if not output.is_dir():
                raise
            return verify_report(output, source)
    return report


def runtime_files():
    paths = {Path(__file__).resolve(), ROOT / "reports/2026_11_29_rooftop_motion_fit/grid.cc"}
    for module in tuple(sys.modules.values()):
        file = getattr(module, "__file__", None)
        if file:
            path = Path(file).resolve()
            if path.suffix == ".py" and any(
                path.is_relative_to(ROOT / d) for d in ("src", "tools", "reports")
            ):
                paths.add(path)
    return sorted(str(p.relative_to(ROOT)) for p in paths)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("burst", type=Path, nargs="?")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--runtime-files", action="store_true", help="list relative paths for staging the worker"
    )
    args = parser.parse_args()
    if args.runtime_files:
        print("\n".join(runtime_files()))
        return
    if not args.burst or not args.output:
        parser.error("supply a recording directory and --output")
    report = run(args.burst, args.output)
    print(f"{args.output} {report['status']} {report['accepted_frames']} accepted frames")


if __name__ == "__main__":
    main()
