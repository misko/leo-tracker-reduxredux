"""Separate eighth-sample timing experiment on the verified matched-filter windows."""

import argparse
import json

import numpy as np
from fine_sync import (
    ARM_SPECS,
    BURST,
    CFO_STEP,
    HERE,
    RADIUS,
    SOURCE_RATE,
    TRIM,
    best,
    read_science,
    wide,
)
from scipy.signal import ZoomFFT

UPSAMPLE = 8
HALF_WIDTH = 48


def interpolate(iq, eighths, length):
    """Windowed-sinc reconstruction; integer phases are copied directly."""
    starts, phase = np.divmod(eighths, UPSAMPLE)
    out = np.empty((len(eighths), length), dtype=np.complex128)
    offsets = np.arange(-HALF_WIDTH, HALF_WIDTH + 1)
    for p in np.unique(phase):
        chosen = phase == p
        cuts = starts[chosen, None] + np.arange(length)
        if p == 0:
            if cuts.min() < 0 or cuts.max() >= len(iq):
                raise ValueError("incomplete native support for integer start")
            out[chosen] = iq[cuts]
            continue
        kernel = np.sinc(p / UPSAMPLE - offsets) * np.kaiser(len(offsets), 8)
        kernel /= kernel.sum()
        lo, hi = cuts.min(), cuts.max() + 1
        if lo - HALF_WIDTH < 0 or hi + HALF_WIDTH > len(iq):
            raise ValueError("incomplete native support for fractional start")
        interp = np.correlate(iq[lo - HALF_WIDTH : hi + HALF_WIDTH], kernel, mode="valid")
        out[chosen] = interp[cuts - lo]
    return out


def powers(iq, eighths, lag, templates, transform):
    parts = []
    for delay, ref in zip((0, lag), templates, strict=True):
        data = interpolate(iq, eighths + (TRIM + delay) * UPSAMPLE, len(ref))
        data /= np.maximum(np.linalg.norm(data, axis=1, keepdims=True), 1e-20)
        parts.append(abs(transform(data * ref.conj())))
    return np.asarray(parts)


def maximum(times, grid, values, *, gate=False):
    """Summed two-symbol score with optional constrained acceptance for both correlations."""
    result = best(times, grid, values, gate_first=gate)
    result["sample_index"] /= UPSAMPLE
    return result


def held_out_clock(rows):
    """Each nominal slot uses a clock trained only on archived hits from opposite slot parity."""
    ticks = np.array([r["slot"] for r in rows])
    out = np.zeros(len(rows))
    for parity in (0, 1):
        train = [r for r in rows if r["slot"] % 2 != parity and r["original"] is not None]
        if len(train) < 2:
            raise ValueError("clock needs distinct training ticks")
        slope, intercept = np.polyfit(
            [r["slot"] for r in train], [r["original"]["sample_index"] for r in train], 1
        )
        out[ticks % 2 == parity] = intercept + slope * ticks[ticks % 2 == parity]
    return np.rint(out * UPSAMPLE).astype(int)


def run(doc, shared=None):
    pairs, source = read_science(BURST)
    if source != doc["source"] or doc["fine_step_hz"] != CFO_STEP:
        raise ValueError("input differs from verified integer-time experiment")
    iq = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    arc = wide.aperture(SOURCE_RATE, source["center_hz"], 1_325_000_000, 56_000_000, None, None)
    templates = [
        t / np.linalg.norm(t)
        for t in wide.sync_templates(wide.axis_model("X")[1], arc.center_bin, arc.width)
    ]
    grid = np.arange(-wide.DEFAULT_CFO_HZ, wide.DEFAULT_CFO_HZ + 1, CFO_STEP)
    transform = ZoomFFT(
        len(templates[0]), [grid[0], grid[-1]], m=len(grid), fs=SOURCE_RATE, endpoint=True
    )
    predicted = held_out_clock(doc["slots"])
    if shared and shared["source"] != source:
        raise ValueError("mismatched fit source")
    rows = []
    for slot, clock in zip(doc["slots"], predicted, strict=True):
        if shared:
            constant = shared["rows_by_model"]["constant"][slot["slot"]]
            fold = shared["folds"][constant["fold"]]
            assert constant["tick"] == slot["slot"] and constant["fold"] == fold["fold"]
            grid = np.array([constant["cfo_hz"]])
            clock = round(
                UPSAMPLE * (fold["origin_samples"] + fold["period_samples"] * slot["slot"])
            )
            rot = np.exp(-2j * np.pi * np.arange(len(templates[0])) * grid[0] / SOURCE_RATE)

            def transform(data, phasor=rot):
                return np.sum(data * phasor, axis=-1, keepdims=True)

        center = round(clock / UPSAMPLE) if shared else slot["clock_sample_index"]
        row = dict(slot=slot["slot"], predicted_sample=float(clock / UPSAMPLE))
        for arm, (shift, lag) in ARM_SPECS.items():
            if center + shift + RADIUS + TRIM + lag + len(templates[0]) + HALF_WIDTH > len(iq):
                shift = -shift
            times = (center + shift) * UPSAMPLE + np.arange(
                -RADIUS * UPSAMPLE, RADIUS * UPSAMPLE + 1
            )
            spectrum = powers(iq, times, lag, templates, transform)
            if shared:
                relative = times - (clock + shift * UPSAMPLE)
                held = relative == 0
                row[arm] = dict(
                    fixed_clock_and_cfo=maximum(times[held], grid, spectrum[:, held, :]),
                    optimized_time_fixed_cfo=maximum(times, grid, spectrum),
                    optimized_time_fixed_cfo_feasible=maximum(times, grid, spectrum, gate=True),
                )
                for tag, mask in {
                    "integer_grid": times % UPSAMPLE == 0,
                    "half_sample_grid": times % (UPSAMPLE // 2) == 0,
                    "quarter_sample_grid": times % (UPSAMPLE // 4) == 0,
                    "predict_plus_minus_one_eighth": abs(relative) <= 1,
                    "predict_plus_minus_two_eighths": abs(relative) <= 2,
                    "predict_plus_minus_three_eighths": abs(relative) <= 3,
                }.items():
                    row[arm][tag] = maximum(times[mask], grid, spectrum[:, mask, :])
                continue
            check = slot[arm]["fine"]
            (ix,) = np.flatnonzero(times == check["sample_index"] * UPSAMPLE)
            (j,) = np.flatnonzero(grid == check["cfo_hz"])
            np.testing.assert_allclose(spectrum[:, ix, j], check["sync"], rtol=1e-5, atol=1e-6)
            h = times == clock + shift * UPSAMPLE
            coarse = grid % 10_000 == 0
            row[arm] = dict(
                coarse=maximum(times, grid[coarse], spectrum[:, :, coarse]),
                coarse_feasible=maximum(times, grid[coarse], spectrum[:, :, coarse], gate=True),
                coarse_opposite_parity_clock=maximum(
                    times[h], grid[coarse], spectrum[:, h, :][:, :, coarse]
                ),
                fine=maximum(times, grid, spectrum),
                feasible=maximum(times, grid, spectrum, gate=True),
                from_opposite_parity_clock=maximum(times[h], grid, spectrum[:, h, :]),
            )
        rows.append(row)
    counts = {
        a: {mode: sum(r[a][mode]["accepted"] for r in rows) for mode in rows[0][a]}
        for a in ARM_SPECS
    }
    return dict(
        source=source,
        original_clock_sha256=doc["native_clock_source_sha256"],
        sample_factor=UPSAMPLE,
        sinc_halfwidth_samples=HALF_WIDTH,
        cfo_step_hz=None if shared else CFO_STEP,
        cfo_bounds_hz=None if shared else [int(grid[0]), int(grid[-1])],
        held_out_fit_source="fit_results.json" if shared else None,
        search_radius_native_samples=RADIUS,
        counts=counts,
        slots=rows,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output")
    parser.add_argument(
        "--shared", action="store_true", help="score the held-out quarter clock and constant CFO"
    )
    args = parser.parse_args()
    fit = json.loads((HERE / "fit_results.json").read_bytes()) if args.shared else None
    report = run(json.loads((HERE / "fine_sync.json").read_bytes()), fit)
    with open(args.output, "x") as output:
        json.dump(report, output, allow_nan=False, separators=(",", ":"))
        output.write("\n")
    print(report["counts"])
