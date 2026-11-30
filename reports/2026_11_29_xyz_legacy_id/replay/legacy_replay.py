"""Replay saved marker-tuned 60 MS/s bursts through the rooftop ID receiver."""

import argparse
import hashlib
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from scipy import signal

HERE = Path(__file__).resolve().parent
REPORTS = HERE.parents[1]
sys.path[:0] = [
    str(REPORTS / name)
    for name in (
        "2026_11_27_xyz_joint",
        "2026_11_29_wide_xyz_layout_probe",
        "2026_11_29_wide_xyz_soft",
    )
]
import multirate_id as mr  # noqa: E402
from campaign_soft import select_clock  # noqa: E402
from id_anchor import frame_report, prepare, rs  # noqa: E402
from layout_probe import bound_input  # noqa: E402

SOURCE_RATE = 60_000_000
SETTINGS = ((10_000_000, 8_000_000), (15_000_000, 12_000_000))
ID_IF = mr.ID_CENTERS[2]


def virtual_receiver(raw, source_center, rate, width, *, target_if_hz=ID_IF):
    """Baseband the physical legacy tuning. Centered FIR keeps the native time origin."""
    shift = target_if_hz - source_center
    if SOURCE_RATE % rate or abs(shift) + width / 2 >= SOURCE_RATE / 2:
        raise ValueError("unsupported projection outside native IQ")
    if rate == mr.RATE:
        base = mr.downconvert(raw, SOURCE_RATE, shift, width)
    else:
        decimation = SOURCE_RATE // rate
        fir = signal.firwin(48 * decimation + 1, width / 2, fs=SOURCE_RATE).astype("float32")
        mixer = np.exp(-2j * np.pi * shift * np.arange(len(raw)) / SOURCE_RATE).astype("complex64")
        base = signal.resample_poly(raw * mixer, 1, decimation, window=fir)
    return np.column_stack((base.real, base.imag))


def clocks(frames, *, diagnostics=None):
    """Partition measured clocks without using any estimated spacecraft ID."""
    todo = list(frames)
    result = []
    while True:
        # Describe the initial hypothesis search over all seeds. Later passes look for
        # disjoint additional clocks after removing already assigned seeds.
        chosen, clock = select_clock(todo, diagnostics=diagnostics if not result else None)
        if not chosen:
            return result
        samples = sorted(r["sample_index"] for r in chosen)
        result.append((samples, clock))
        used = set(samples)
        todo = [r for r in todo if r["sample_index"] not in used]


def valid(t, n):
    # The unchanged reader samples through +234 at the off-time control (+3200).
    return (t > 100) & (t < n - 3500)


def fill_grid(starts, period, n):
    slots = np.rint((starts - starts[0]) / period)
    origin = np.median(starts - slots * period)
    ticks = np.arange(math.floor(-origin / period), math.ceil((n - origin) / period) + 1)
    grid = origin + ticks * period
    return grid[valid(grid, n)]


def score(narrow, times, cfo, native_rate):
    if len(times) < 16:
        return dict(status="fewer than 8 epochs in each half", epochs=len(times))
    if native_rate == mr.RATE and not mr.narrow_coverage(cfo, mr.SYNC_BW):
        return dict(status="outside legacy measured ID/control band", epochs=len(times))
    report = frame_report(narrow, times, cfo)
    return dict(
        epochs=len(times),
        status=report["decision"]["status"],
        decision=report["decision"],
        **({"next_id_bit": report["next_id_bit"]} if "next_id_bit" in report else {}),
        fits=report["fits"],
    )


def run_rate(raw, d, groups, rate, width):
    source_center = d["capture_center_hz"]
    native = virtual_receiver(raw, source_center, rate, width)
    blind = mr.decode(native, rate, width, ID_IF, 0, 0, channel=2)
    narrow = mr.project(native, rate, width, ID_IF, 2)
    rows = d["candidates"]
    by_sample = {r["sample_index"]: r for r in rows}
    times = np.asarray([r["sample_index"] * mr.RATE / SOURCE_RATE for r in rows])
    cfos = np.asarray([r["cfo_hz"] for r in rows])
    safe = valid(times, len(narrow))
    sss = prepare()[0]
    events = []
    if np.any(safe):
        _, _, q = rs.pool.extract(narrow, times[safe], cfos[safe], sss)
        # The weight used by the original sync-weighted fit is max(q - .30, 0)^2.
        _, _, q_control = rs.pool.extract(narrow, times[safe] + 3200, cfos[safe], sss)
        events = [
            dict(
                native_sample=rows[i]["sample_index"],
                cfo_hz=rows[i]["cfo_hz"],
                id_band_q=float(a),
                off_time_q=float(b),
            )
            for i, a, b in zip(np.flatnonzero(safe), q, q_control, strict=True)
        ]
    tracks = []
    for starts, clock in groups:
        t = np.asarray(starts) * mr.RATE / SOURCE_RATE
        f = np.asarray([by_sample[s]["cfo_hz"] for s in starts])
        within = valid(t, len(narrow))
        # Repeat on all predicted 750 Hz slots using the measured clock, holding CFO at the median.
        grid = fill_grid(t, clock["period_samples"] * mr.RATE / SOURCE_RATE, len(narrow))
        tracks.append(
            dict(
                native_samples=starts,
                clock=clock,
                measured=score(narrow, t[within], f[within], rate),
                interpolated=score(narrow, grid, np.full(len(grid), np.median(f)), rate),
            )
        )
    return dict(blind=blind, checked_events=events, tracks=tracks)


def burst(path):
    doc = path.read_bytes()
    d = json.loads(doc)
    if (
        d["sample_rate_hz"] != SOURCE_RATE
        or abs(d["capture_center_hz"] - 1_328_046_875) > 10
        or d["source"]["samples"] != SOURCE_RATE // 20
        or d["source"]["start_sample"]
    ):
        raise ValueError("unexpected native acquisition")
    raw = bound_input(d)
    groups = clocks(d["candidates"])
    return dict(
        name=path.parent.name,
        wide_sync=d["sync_pairs"],
        wide_cfo=[r["cfo_hz"] for r in d["candidates"]],
        center_hz=d["capture_center_hz"],
        usable_offsets_hz=d["usable_offsets_hz"],
        sync_sha256=hashlib.sha256(doc).hexdigest(),
        iq_sha256=d["source"]["iq_window_sha256"],
        rates={rate: run_rate(raw, d, groups, rate, width) for rate, width in SETTINGS},
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("campaign", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--workers", type=int, default=4)
    args = p.parse_args()
    paths = sorted(args.campaign.glob("analysis/burst-*/sync.json"))
    if len(paths) != 48 or args.output.exists():
        p.error("expected 48 analyzed bursts and a new output")
    with ThreadPoolExecutor(args.workers) as workers:
        data = list(workers.map(burst, paths))
    with args.output.open("x") as stream:
        json.dump(
            dict(
                decoder_path=mr.__file__,
                clock_selector=select_clock.__module__,
                id_if_hz=ID_IF,
                settings=SETTINGS,
                bursts=data,
            ),
            stream,
            indent=2,
            allow_nan=False,
        )
        stream.write("\n")
