"""Build FULLSAMP07's two bounded Cartesian readers directly from one verified rooftop burst."""

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

import numpy as np

from tools.rooftop_burst_replay import (
    channel_reference,
    field_soft,
    fullsamp04,
    fullsamp07,
    fullsamp07_production,
    profile_source,
    sync,
)
from tools.rooftop_burst_replay.fullsamp05_windows import receiver_folds
from tools.rooftop_burst_replay.payload import HALF_WIDTH, FractionalFields, fields, xyz

READERS = ("joint-129", "sss-17")


def four_placements(reader, placements, cfo):
    mask = reader.arc.covered(fields.DATA, cfo)
    grids = [
        channel_reference.grids(reader.samples, start, cfo, reader.arc) for start in placements
    ]
    native = []
    for method in READERS:
        target, early, late = [
            channel_reference.masked_products(grid, mask, method) for grid in grids
        ]
        products = np.stack((*target, early[0], late[0]))
        words = field_soft.record_soft(products, mask, bounded=True)
        native.append(np.stack([words[axis] for axis in "xyz"], axis=1))
    return np.asarray(native, dtype=np.float32)


def extract_clock(reader, track, source, recording, clock):
    targets = [
        (row["slot"], row["target"])
        for row in track["slots"]
        if row["target"] is not None and row["target"]["accepted"]
    ]
    starts = [target["sample_index"] for _, target in targets]
    aperture = (int(fields.T.min()) - HALF_WIDTH, int(fields.T.max()) + HALF_WIDTH)
    plan = xyz.soft.window_plan(
        starts, len(reader.samples), source["sample_rate_hz"], num_blocks=1, aperture=aperture
    )
    clean = xyz.clean_apertures(plan, reader.rails)
    lower, upper = channel_reference.FRACTIONAL_APERTURE
    rows = []
    for slot, target in targets:
        start, cfo = target["sample_index"], target["cfo_hz"]
        if start not in clean:
            continue
        shifts = clean[start][1]
        placements = start + np.asarray((0, *shifts))
        if np.any(placements + lower < 0) or np.any(placements + upper >= len(reader.samples)):
            continue
        left = np.searchsorted(reader.rails, np.ceil(placements + lower))
        right = np.searchsorted(reader.rails, np.floor(placements + upper), side="right")
        if np.any(left != right):
            continue
        evidence = four_placements(reader, placements, cfo)
        if not float(8 * start).is_integer():
            raise ValueError("frame start is outside the eighth-sample grid")
        counter = 8 * source["first_sample_sequence"] + int(8 * start)
        rows.append((slot, counter, cfo, shifts, evidence))
    counters = np.asarray([r[1] for r in rows], dtype=np.int64)
    relative = counters - 8 * source["capture_first_sample_sequence"]
    return dict(
        schema=fullsamp07.INPUT_SCHEMA,
        recording=recording,
        clock=clock,
        slot=np.asarray([r[0] for r in rows], dtype=np.int64),
        counter8=counters,
        fold=receiver_folds(recording, relative),
        time_s=relative / (8 * source["sample_rate_hz"]),
        cfo_hz=np.asarray([r[2] for r in rows], dtype=float),
        displacements=np.asarray([r[3] for r in rows], dtype=int).reshape(-1, 2),
        soft=np.asarray([r[4] for r in rows], dtype=np.float32).reshape(-1, 2, 4, 3, 64),
    )


def analyze(recording, output, *, prefix_only=False):
    pairs, source, receipt = profile_source.read(recording, include_fleet_context=False)
    if receipt["schema"] != profile_source.SECOND_SCHEMA:
        raise ValueError("FULLSAMP07 raw replay requires a verified one-second capture")
    _, samples, source, stats = next(profile_source.views(pairs, source, receipt))
    iq = np.empty(len(samples), dtype="complex64")
    iq.real, iq.imag = samples[:, 0], samples[:, 1]
    found = sync.recover(iq, source)
    manifest = dict(
        schema="leo.fullsamp07-bounded-rf-recording/v1",
        recording=recording.name,
        source_manifest_sha256=source["manifest_sha256"],
        source_verified_sha256=source["verified_sha256"],
        first_sample_sequence=source["first_sample_sequence"],
        end_sample_sequence=source["end_sample_sequence"],
        sample_rate_hz=source["sample_rate_hz"],
        actual_if_hz=source["center_hz"],
        rf_bandwidth_hz=receipt["rf_bandwidth_hz"],
        science_iq_sha256=source["iq_sha256"],
        directory_bytes=field_soft.LAYOUT,
        readers=READERS,
        placements=fullsamp07.PLACEMENTS,
        axes=list("XYZ"),
        bit_order="LSB 0 to MSB 63",
        seeds=found["seed_count"],
        wrong_spacing_seeds=found["seed_wrong_spacing_count"],
        clocks=[],
    )
    if found["tracks"]:
        reader = FractionalFields(iq, samples, source, recording, receipt=stats)
    for number, track in enumerate(found["tracks"], 1):
        expanded, audit, _ = fullsamp04.acquire(iq, source, track)
        data = extract_clock(reader, expanded, source, recording.name, number)
        data.update(
            source_manifest_sha256=source["manifest_sha256"],
            source_verified_sha256=source["verified_sha256"],
        )
        filename = f"clock-{number:02d}.npz"
        path = output / filename
        np.savez_compressed(path, **data)
        artifact_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        estimator = fullsamp07 if prefix_only else fullsamp07_production
        fit = estimator.analyze_clock(
            recording.name,
            number,
            *(data[k] for k in ("slot", "counter8", "time_s", "fold")),
            data["soft"][:, 0],
            data["soft"][:, 1],
        )
        fit.update(native_sha256=artifact_hash, source_manifest_sha256=source["manifest_sha256"])
        fit_path = output / f"clock-{number:02d}-fit.json"
        fit_path.write_text(json.dumps(fit, separators=(",", ":"), allow_nan=False) + "\n")
        manifest["clocks"].append(
            dict(
                clock=number,
                baseline_starts=audit["baseline_starts"],
                accepted_starts=audit["accepted_starts"],
                aperture_clean_frames=len(data["slot"]),
                all_placements_all_bits_finite_frames=fit["clean_frames"],
                finite_target_frame_bits=np.isfinite(data["soft"][:, :, 0])
                .all(1)
                .sum((0, 2))
                .tolist(),
                artifact=filename,
                sha256=artifact_hash,
                fit_artifact=fit_path.name,
                fit_sha256=hashlib.sha256(fit_path.read_bytes()).hexdigest(),
                predicted_held_frames=fit["predicted_frames"],
            )
        )
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, allow_nan=False) + "\n")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument(
        "--prefix-only", action="store_true", help="replay the original symmetric prefix draft"
    )
    parser.add_argument(
        "output", type=Path, help="new directory for the manifest and per-clock arrays"
    )
    args = parser.parse_args()
    args.output = args.output.resolve()
    if args.output.is_relative_to(args.recording.resolve()) or args.output.is_relative_to(
        "/mnt/qnap01"
    ):
        parser.error("choose a local output directory outside the capture")
    if args.output.exists():
        parser.error("output already exists")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as stage:
        result = analyze(args.recording, Path(stage), prefix_only=args.prefix_only)
        Path(stage).rename(args.output)
    print(json.dumps({"recording": result["recording"], "clocks": result["clocks"]}))


if __name__ == "__main__":
    main()
