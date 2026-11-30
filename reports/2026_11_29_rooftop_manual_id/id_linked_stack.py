"""Test repeated coordinate polarities only on tracks passing the independent RF ID test."""

import argparse
import json
from pathlib import Path

import numpy as np
from record_fields import AXES, BASE, DATA, MEASURED_EDGES, SOURCE_RATE, aperture, read_science, sha

# isort: split
# record_fields loads the legacy decoder and registers its research-module paths.
import soft_replay as soft  # noqa: E402
from campaign_soft import clean_apertures  # noqa: E402


def visible_fields(arc, cfo):
    field = BASE + 24 * 8 + AXES.ravel()
    covered = arc.covered(DATA, cfo)
    return covered[field], covered[field + 1]


def campaign_test(rows, null_maximum, family):
    for row in rows:
        p = float(np.mean(null_maximum >= row["margin"] - 1e-12))
        row["single_track_max_p"] = p
        row["adjusted_p"] = min(1.0, p * family)
        row["passes"] = bool(row["margin"] > 0 and row["adjusted_p"] <= 0.05)
        next_carrier = row["next_carrier_halves"]
        sign = 1 - 2 * row["hypothesis"]
        row["beats_next_carrier_both_halves"] = bool(
            next_carrier is not None
            and min(sign * np.array(row["nominal_halves"]) - abs(np.array(next_carrier))) > 0
        )


def track_evidence(root, sync_file, track, family):
    detector = json.loads(sync_file.read_bytes())
    selected = set(track["native_samples"])
    frames = [row for row in detector["sync_rows"] if row["sample_index"] in selected]
    pairs, source = read_science(root / sync_file.parent.name)
    if len(selected) != len(frames) or source != detector["source"]:
        raise ValueError("ID track and raw science observation differ")
    arc = aperture(SOURCE_RATE, source["center_hz"], 1_325_000_000, 56e6, *MEASURED_EDGES)
    samples = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    plan = soft.window_plan(selected, len(pairs), SOURCE_RATE)
    count_before_rails = len(plan)
    receipt = json.loads((root / sync_file.parent.name / "verified.json").read_bytes())
    stats = receipt["per_frame_statistics"][0]
    rails = np.flatnonzero(
        ((pairs == stats["adc_minimum"]) | (pairs == stats["adc_maximum"])).any(axis=1)
    )
    if len(rails) != receipt["clipped_samples"]:
        raise ValueError("rail count differs from sealed receipt")
    plan = clean_apertures(plan, rails)
    used, z = soft.extract(
        samples, frames, SOURCE_RATE, SOURCE_RATE, center=arc.center_bin, plan=plan
    )
    for rec, arms in zip(used, z, strict=True):
        nominal, neighbor = visible_fields(arc, rec["cfo_hz"])
        arms[:4, ~nominal] = np.nan
        arms[4, ~neighbor] = np.nan
    block_indices = [row["block"] for row in used]
    blocks, means = soft.block_means(z.real, block_indices)
    rows, null = soft.inference(blocks, means)
    if rows:
        campaign_test(rows, null, family)
    return dict(
        source=source,
        sync_sha256=sha(sync_file.read_bytes()),
        low15=track["full"]["low15"],
        low16=track["full"]["low16"],
        layout_bytes=24,
        matched_starts=len(frames),
        excluded_clipped=count_before_rails - len(used),
        used_epochs=len(used),
        used_samples=[row["sample_index"] for row in used],
        block_counts=np.bincount(block_indices, minlength=soft.NUM_BLOCKS).tolist(),
        family=family,
        tested_by_axis={axis: sum(r["axis"] == axis for r in rows) for axis in "XYZ"},
        passed=[r for r in rows if r["passes"]],
        high_prefix_bits=soft.prefix_lengths(rows),
        decisions=rows,
    )


def run(root, family):
    tracks = [
        (p, track)
        for p in sorted((root / "id-analysis").glob("burst-*/wide_clock.json"))
        for track in json.loads(p.read_bytes())["measured_clock_tracks"]
        if track["full"].get("low15") is not None
    ]
    if family < len(tracks) or family < 1:
        raise ValueError("family must cover every ID-bearing clock searched")
    return [track_evidence(root, p, track, family) for p, track in tracks]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("campaign", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--family", type=int, required=True)
    args = p.parse_args()
    reports = run(args.campaign.resolve(), args.family)
    with args.output.open("x") as out:
        json.dump(reports, out, indent=2, allow_nan=False)
        out.write("\n")
