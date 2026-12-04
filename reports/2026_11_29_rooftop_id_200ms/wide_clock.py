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
from leo.contracts.starlink_frequency import (  # noqa: E402
    SECOND_XYZ_RF_BANDWIDTH_HZ,
    channel_center_if_hz,
    channel_from_id_if,
)


def marker_aperture(
    center, low=None, high=None, *, channel=None, rf_bandwidth_hz=SECOND_XYZ_RF_BANDWIDTH_HZ
):
    carrier = channel_center_if_hz(channel_from_id_if(center) if channel is None else channel)
    return wide.aperture(SOURCE_RATE, center, carrier, rf_bandwidth_hz, low, high)


def source_aperture(source, *, reference_edges=()):
    """The measured relative passband belongs to the 56 MHz RF filter setting."""
    bandwidth = source.get("rf_bandwidth_hz", SECOND_XYZ_RF_BANDWIDTH_HZ)
    edges = reference_edges if bandwidth == SECOND_XYZ_RF_BANDWIDTH_HZ else ()
    return marker_aperture(
        source["center_hz"], *edges, channel=source.get("channel"), rf_bandwidth_hz=bandwidth
    )


def preambles(
    raw,
    center,
    block=3_000_000,
    *,
    diagnostics=None,
    channel=None,
    block_cache=None,
    origin=0,
    rf_bandwidth_hz=SECOND_XYZ_RF_BANDWIDTH_HZ,
):
    arc = marker_aperture(center, channel=channel, rf_bandwidth_hz=rf_bandwidth_hz)
    templates = wide.sync_templates(wide.axis_model("X")[1], arc.center_bin, arc.width)
    pad = 3000
    actual, wrong = [], []
    for start in range(0, len(raw), block):
        end = min(start + block, len(raw))
        left, right = max(0, start - pad), min(len(raw), end + pad)
        core = (start - left + TRIM, end - left + TRIM)
        # The cache belongs to one verified recording. Include both padded edges
        # so the two blocks touching the half boundary get independent searches.
        key = (
            center,
            channel,
            rf_bandwidth_hz,
            origin + left,
            origin + right,
            core,
            diagnostics is not None,
        )
        if block_cache is not None and key in block_cache:
            hits, controls, block_stats = block_cache[key]
        else:
            block_stats = None
            if diagnostics is not None:
                block_stats = {
                    arm: dict(best_coarse=None, coarse_peaks=0) for arm in ("target", "wrong_lag")
                }
            hits, controls = wide.acquisition(
                raw[left:right],
                templates,
                wide.DEFAULT_CFO_HZ,
                diagnostics=block_stats,
                core=core,
                sample_offset=-TRIM,
            )
            if block_cache is not None:
                block_cache[key] = (hits, controls, block_stats)
        if diagnostics is not None:
            for arm, stats in block_stats.items():
                diagnostics[arm]["coarse_peaks"] += stats["coarse_peaks"]
                best = stats["best_coarse"]
                previous = diagnostics[arm]["best_coarse"]
                if best is not None and (previous is None or best["sum"] > previous["sum"]):
                    diagnostics[arm]["best_coarse"] = dict(
                        best, sample_index=left + best["sample_index"]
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
