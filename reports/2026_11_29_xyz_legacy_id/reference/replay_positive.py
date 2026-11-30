"""Replay the individual ID-positive dwells in two archived rooftop reference sessions."""

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import numpy as np

REPORTS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPORTS / "2026_11_27_xyz_joint"))
import multirate_id as legacy  # noqa: E402
from id_anchor import PERIOD, frame_report  # noqa: E402

COHORTS = (
    (
        Path("/srv/bulk/leo/research/20261128-manual-ten-highxyz/10a"),
        Path("/srv/bulk/leo/research/20261128-manual-ten-highxyz-analysis/10a/individual.json"),
    ),
    (
        Path("/srv/bulk/leo/research/20261128-rate15-rep-Sivt2X/window2"),
        REPORTS / "2026_11_28_rate15_replication/window2/individual.json",
    ),
)


def hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def clock_samples(track):
    # refine_sync uses one common offset and CFO for the entire fitted clock.
    return track["first_frame_sample"] + np.arange(track["frames"]) * (
        PERIOD * (1 + track["slope_ppm"] * 1e-6)
    )


def subsets(total, length):
    """Nonoverlapping full native subwindows, in time order."""
    if length <= 0 or total < 0:
        raise ValueError("invalid span")
    return [(first, first + length) for first in range(0, total - length + 1, length)]


def fit_summary(fits, expected):
    words = [v[k] for v in fits.values() for k in ("early_number", "late_number")]
    return dict(
        words_agree=len(set(words)) == 1,
        expected_words=sum(w == expected for w in words),
        hamming_to_expected=[int(w ^ expected).bit_count() for w in words],
        held_correct=[v[k] for v in fits.values() for k in ("early_held", "late_held")],
    )


def decision(result, expected_word=None):
    summaries = {
        k: fit_summary(v, expected_word)
        for k, v in result.get("fits", {}).items()
        if expected_word is not None
    }
    return dict(
        low15=result["decision"]["number"],
        low16=result.get("next_id_bit", {}).get("first_slot", {}).get("contiguous_low16"),
        outcome=result["decision"]["status"],
        rejected_by=result["decision"].get("reasons"),
        positive_controls=result["decision"].get("qualified_controls", []),
        fits=result["decision"].get("primary_fits", {}),
        check=summaries,
    )


def run_visit(base, visit, rate, width):
    # The original individual positive, independently of any later short-window results.
    expected = [
        t for t in visit["id_replay"]["windows"][0]["tracks"] if t["decision"]["number"] is not None
    ]
    if len(expected) != 1:
        raise ValueError("expected one qualifying clock per positive reference dwell")
    center = visit["observed_if_hz"]
    path = base / visit["path"]
    replayed = legacy.replay(path, visit["sha256"], rate, width, center, [0])
    measured = [t for t in replayed["windows"][0]["tracks"] if t["decision"]["number"] is not None]
    if measured != expected:
        raise ValueError(f"full-window replay differs from original decision for {path}")
    (track,) = measured
    nominal = clock_samples(track)
    if abs(nominal[-1] - track["last_frame_sample"]) > 1e-3:
        raise ValueError("unable to reproduce the full-dwell refined timing")
    pairs = np.memmap(path, mode="r", dtype="<i2").reshape(-1, 2)

    def evaluate(start, end):
        data = pairs[start:end]
        blind = legacy.decode(data, rate, width, center, 0, start)
        projected = legacy.project(data, rate, width, center)
        local = nominal - start * legacy.RATE / rate
        times = local[(local > 100) & (local < len(projected) - 3500)]
        cfo = np.full(len(times), track["cfo_hz"])
        # The time and frequency come from the whole-dwell raw IQ. No ID is supplied to the fit.
        read = frame_report(projected, times, cfo)
        return dict(
            native_start=start,
            samples=len(data),
            blind_searchable=blind["searchable"],
            blind_integration_slots=blind["integrated_frames"],
            blind=[decision(t) for t in blind["tracks"]],
            transferred_frames=len(times),
            transferred=decision(read, track["decision"]["number"]),
        )

    rows = [evaluate(start, end) for start, end in subsets(len(pairs), rate // 20)]
    prefixes = {str(ms): evaluate(0, rate * ms // 1000) for ms in (75, 100, 150, 200)}
    return dict(
        path=str(path),
        sha256=visit["sha256"],
        rate_hz=rate,
        bandwidth_hz=width,
        observed_if_hz=center,
        native_samples=len(pairs),
        cfo_hz=track["cfo_hz"],
        blind_frames=track["frames"],
        blind=decision(track),
        matched_original_track_exactly=True,
        windows=rows,
        first_ms=prefixes,
    )


def run(workers):
    cohorts = []
    for base, oldpath in COHORTS:
        original = json.loads(oldpath.read_bytes())
        if original["receiver_lanes"] != [0]:
            raise ValueError("only native single-lane recordings are supported")
        receipt = hash_file(base / "capture.jsonl")
        if original["capture_jsonl_sha256"] != receipt:
            raise ValueError("reference receipt differs")
        visits = original["visits"]
        keep = [
            v
            for v in visits
            if any(
                t["decision"]["number"] is not None for t in v["id_replay"]["windows"][0]["tracks"]
            )
        ]
        rate, width = original["source_rate_hz"], original["analog_width_hz"]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(partial(run_visit, base, rate=rate, width=width), keep))
        cohorts.append(
            dict(
                source=str(base),
                receipt_sha256=receipt,
                original=str(oldpath),
                original_sha256=hash_file(oldpath),
                source_id_visits=len(visits),
                positive_id_visits=len(keep),
                results=results,
            )
        )
    return cohorts


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--workers", type=int, default=3)
    a = p.parse_args()
    result = run(a.workers)
    with a.output.open("x") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")
