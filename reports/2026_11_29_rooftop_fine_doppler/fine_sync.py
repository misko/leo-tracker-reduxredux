"""Replay all clock opportunities in burst 004 with the frozen matched filters and fine CFO."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from scipy.signal import ZoomFFT

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026_11_29_rooftop_id_200ms"))
from wide_clock import SOURCE_RATE, read_science, wide  # noqa: E402

from leo.analysis.starlink.interior_waveform import SLOT, TRIM  # noqa: E402

BURST = Path("/srv/bulk/leo/research/20261129-roof20-manual-id-200ms/burst-004")
ORIGINAL_SHA = "94c7aac3476d71ead0d12bfd49cb611440ecc52c19b8b2fc5a698fc97e728a92"
CFO_STEP = 250
COARSE_STEP = 10_000
RADIUS = 3
ARM_SPECS = {
    "target": (0, SLOT),
    "wrong_lag": (0, SLOT + 100),
    "time_342us": (20526, SLOT),
    "time_620us": (37218, SLOT),
}


def scores(iq, centers, lag, templates, transform):
    """Evaluate both matched filters at every specified start and transform frequency."""
    parts = []
    for shift, ref in zip((0, lag), templates, strict=True):
        cuts = centers[:, None] + TRIM + shift + np.arange(len(ref))
        if cuts.min() < 0 or cuts.max() >= len(iq):
            raise ValueError("incomplete preamble or control")
        samples = iq[cuts]
        energy = np.linalg.norm(samples, axis=1, keepdims=True)
        window = samples * ref.conj() / np.maximum(energy, 1e-20)
        parts.append(abs(transform(window)))
    return np.asarray(parts)


def best(centers, grid, values, *, gate_first=False):
    total = values.sum(axis=0)
    eligible = (np.min(values, axis=0) >= 0.25) & (total >= 0.70)
    ranked = np.where(eligible, total, -np.inf) if gate_first and eligible.any() else total
    timing, frequency = np.unravel_index(np.argmax(ranked), total.shape)
    return dict(
        sample_index=int(centers[timing]),
        cfo_hz=int(grid[frequency]),
        sync=values[:, timing, frequency].tolist(),
        accepted=bool(eligible[timing, frequency]),
    )


def feasible_ranges(grid, values):
    """Inclusive CFO ranges at which some searched arrival meets both frozen gates."""
    valid = ((values.min(axis=0) >= 0.25) & (values.sum(axis=0) >= 0.70)).any(axis=0)
    edges = np.flatnonzero(np.diff(np.r_[False, valid, False]))
    return [[int(grid[i]), int(grid[j - 1])] for i, j in edges.reshape(-1, 2)]


def clock_grid(clock, n):
    starts = np.asarray(clock["native_samples"])
    period = clock["clock"]["period_samples"]
    ticks = np.rint((starts - starts[0]) / period).astype(int)
    origin = float(np.mean(starts - ticks * period))
    predicted = np.rint(np.arange(origin, n, period)).astype(int)
    if len(set(ticks)) != len(ticks) or np.max(abs(starts - predicted[ticks])) > RADIUS:
        raise ValueError("frozen detected starts disagree with search time boundaries")
    return ticks, origin, predicted


def run():
    pairs, source = read_science(BURST)
    raw = (BURST.parent / "id-analysis" / BURST.name / "wide_clock.json").read_bytes()
    frozen = json.loads(raw)
    if hashlib.sha256(raw).hexdigest() != ORIGINAL_SHA or frozen["source"] != source:
        raise ValueError("frozen clock/source mismatch")
    (track,) = frozen["measured_clock_tracks"]
    ticks, origin, predicted = clock_grid(track, len(pairs))
    by_sample = {r["sample_index"]: r for r in frozen["sync_rows"]}
    old = {k: by_sample[s] for k, s in zip(ticks, track["native_samples"], strict=True)}
    iq = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    arc = wide.aperture(SOURCE_RATE, source["center_hz"], 1_325_000_000, 56_000_000, None, None)
    templates = wide.sync_templates(wide.axis_model("X")[1], arc.center_bin, arc.width)
    templates = [np.asarray(t, dtype=complex) / np.linalg.norm(t) for t in templates]
    grid = np.arange(-wide.DEFAULT_CFO_HZ, wide.DEFAULT_CFO_HZ + 1, CFO_STEP)
    transform = ZoomFFT(
        len(templates[0]), [grid[0], grid[-1]], m=len(grid), fs=SOURCE_RATE, endpoint=True
    )
    coarse = slice(None, None, COARSE_STEP // CFO_STEP)
    slots = []
    for tick, guess in enumerate(predicted):
        row = dict(slot=tick, clock_sample_index=int(guess), original=old.get(tick))
        for name, (offset, lag) in ARM_SPECS.items():
            if guess + offset + RADIUS + lag + TRIM + len(templates[0]) > len(iq):
                offset = -offset
            centers = guess + offset + np.arange(-RADIUS, RADIUS + 1)
            power = scores(iq, centers, lag, templates, transform)
            row[name] = dict(
                coarse=best(centers, grid[coarse], power[:, :, coarse]),
                coarse_feasible=best(centers, grid[coarse], power[:, :, coarse], gate_first=True),
                fine=best(centers, grid, power),
                fine_feasible=best(centers, grid, power, gate_first=True),
                passing_cfo_intervals_hz=feasible_ranges(grid, power),
            )
        if row["original"] is not None:
            r = row["original"]
            c = np.flatnonzero(grid == r["cfo_hz"]).item()
            start = np.array([r["sample_index"]])
            rebuilt = scores(iq, start, SLOT, templates, transform)[:, 0, c]
            np.testing.assert_allclose(rebuilt, r["sync"], rtol=1e-5, atol=1e-6)
        slots.append(row)
    return dict(
        source=source,
        native_clock_source_sha256=ORIGINAL_SHA,
        input_burst=BURST.name,
        rate_hz=SOURCE_RATE,
        nominal_frame_rate_hz=750,
        clock_origin_sample=origin,
        period_samples=track["clock"]["period_samples"],
        radius_native_samples=RADIUS,
        search_cfo_hz=[int(grid[0]), int(grid[-1])],
        coarse_step_hz=COARSE_STEP,
        fine_step_hz=CFO_STEP,
        min_each_sync=0.25,
        min_sum_sync=0.70,
        counts={
            arm: {
                k: sum(r[arm][k]["accepted"] for r in slots)
                for k in ("coarse", "coarse_feasible", "fine", "fine_feasible")
            }
            for arm in ARM_SPECS
        },
        slots=slots,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    result = run()
    with args.output.open("x") as output:
        json.dump(result, output, separators=(",", ":"), allow_nan=False)
        output.write("\n")
    print(result["counts"])
