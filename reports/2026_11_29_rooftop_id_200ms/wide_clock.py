"""Read the same ID field on frame starts located by the native 60 MS/s preambles."""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from compare_id import SOURCE_RATE, decision, mr, read_science, valid, virtual_receiver
from legacy_replay import clocks, score

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026_11_29_wide_xyz_decoder"))
import recover_xyz as wide  # noqa: E402

from leo.analysis.starlink.interior_waveform import TRIM  # noqa: E402
from leo.contracts.starlink_frequency import channel_center_if_hz, channel_from_id_if  # noqa: E402


def marker_aperture(center, low=None, high=None):
    carrier = channel_center_if_hz(channel_from_id_if(center))
    return wide.aperture(SOURCE_RATE, center, carrier, 56_000_000, low, high)


def preambles(raw, center, block=3_000_000, *, diagnostics=None):
    arc = marker_aperture(center)
    templates = wide.sync_templates(wide.axis_model("X")[1], arc.center_bin, arc.width)
    pad = 3000
    actual, wrong = [], []
    for start in range(0, len(raw), block):
        end = min(start + block, len(raw))
        left, right = max(0, start - pad), min(len(raw), end + pad)
        options = {}
        if diagnostics is not None:
            options = dict(
                diagnostics=diagnostics,
                core=(start - left + TRIM, end - left + TRIM),
                sample_offset=left - TRIM,
            )
        hits, controls = wide.acquisition(
            raw[left:right], templates, wide.DEFAULT_CFO_HZ, **options
        )
        for candidates, output in ((hits, actual), (controls, wrong)):
            for r in candidates:
                i = left + r["sample_index"]
                if start <= i < end:
                    output.append({**r, "sample_index": i})
    return actual, wrong


def evaluate(narrow, samples, cfos, first, last):
    t = samples * mr.RATE / SOURCE_RATE - first
    ok = valid(t, last - first)
    test = score(narrow[first:last], t[ok], cfos[ok], mr.RATE)
    if "decision" in test:
        return dict(epochs=test["epochs"], **decision(test))
    return dict(epochs=test["epochs"], low15=None, low16=None, status=test["status"])


def run(path):
    pairs, meta = read_science(path)
    raw = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    source = meta["center_hz"]
    narrow = virtual_receiver(raw, source, mr.RATE, mr.SYNC_BW)
    actual, controls = preambles(raw, source)
    freqs = {r["sample_index"]: r["cfo_hz"] for r in actual}
    quarter = len(narrow) // 4
    tracks = []
    for starts, clock in clocks(actual):
        offsets = np.asarray([freqs[t] for t in starts])
        samples = np.asarray(starts)
        tracks.append(
            dict(
                clock=clock,
                native_samples=starts,
                full=evaluate(narrow, samples, offsets, 0, len(narrow)),
                quarters=[
                    evaluate(narrow, samples, offsets, q * quarter, (q + 1) * quarter)
                    for q in range(4)
                ],
            )
        )
    return dict(
        source=meta,
        id_band_center_hz=mr.ID_CENTERS[channel_from_id_if(source)],
        sync_pairs=len(actual),
        wrong_spacing_pairs=len(controls),
        sync_rows=actual,
        wrong_spacing_rows=controls,
        measured_clock_tracks=tracks,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    result = run(args.source)
    with args.output.open("x") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")
