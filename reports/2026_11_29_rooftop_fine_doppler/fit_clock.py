"""Cross-fit the timing line and a 250 Hz carrier correction on the 31334 burst."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026_11_29_rooftop_id_200ms"))
from wide_clock import SOURCE_RATE, read_science, wide  # noqa: E402

RATE = SOURCE_RATE
TICK = RATE // 750
TRIM = 12
SPS = 264
GRID = np.arange(-240_000, 40_001, 250)
DELAYS = np.arange(-2, 3)
SLOPES = np.arange(-150_000, 150_001, 2_500)
WRONG_LAGS = [-151, -100, -71, -43, 43, 71, 100, 151]
OFF_TIME = np.r_[np.linspace(-24_000, -1_000, 16), np.linspace(1_000, 24_000, 16)].astype(int)


def strict(p, s):
    return (np.minimum(p, s) >= 0.25) & (p + s >= 0.70)


def relaxed(p, s):
    return (np.minimum(p, s) >= 0.20) & (p + s >= 0.58)


def clock_holdout(direct, ticks, fold):
    """Use the nominal clock only for indexing and fit timing on other quarters."""
    samples = np.array([r["sample_index"] for r in direct])
    labels = np.rint(samples / TICK - 0.5).astype(int)
    selected = np.minimum(labels * 4 // len(ticks), 3) != fold
    period, origin = np.polyfit(labels[selected], samples[selected], 1)
    if abs(period - TICK) > 5:
        raise ValueError("lost the original 750 Hz clock")
    predicted = np.rint(origin + period * ticks).astype(int)
    return predicted, dict(
        period_samples=period, origin_samples=origin, trained_on_original_starts=int(selected.sum())
    )


def inputs(raw, centers, template):
    sample = centers[:, None, None] + DELAYS[None, :, None] + np.arange(len(template))
    values = raw[sample]
    scale = np.maximum(np.linalg.norm(values, axis=-1, keepdims=True), 1e-10)
    return values / scale * template.conj()


def spectrum(raw, starts, refs):
    rotations = np.exp(-2j * np.pi * np.arange(len(refs[0]))[:, None] * GRID / RATE).astype(
        "complex64"
    )
    p, s = [
        abs(inputs(raw, starts + TRIM + lag, ref) @ rotations)
        for lag, ref in zip((0, SPS), refs, strict=True)
    ]
    index = np.argmax(p + s, axis=1)[:, None, :]
    return [np.take_along_axis(a, index, axis=1).squeeze(1) for a in (p, s)]


def rounded_indices(freq):
    idx = np.rint((freq - GRID[0]) / (GRID[1] - GRID[0])).astype(int)
    if idx.min() < 0 or idx.max() >= len(GRID):
        raise ValueError("shared CFO outside grid")
    return idx


def models(p, s, train, t, seed):
    """Fit shared CFO by mean preamble strength or by locked count with a strength tiebreak."""
    offsets = np.arange(seed - 40_000, seed + 40_001, 250)
    itrain = np.flatnonzero(train)[:, None]
    total = p + s
    locked = strict(p, s)
    winning = {}
    for slope in SLOPES:
        idx = rounded_indices(offsets + t[train, None] * slope)
        mean = total[itrain, idx].mean(axis=0)
        count = locked[itrain, idx].sum(axis=0)
        if slope == 0:
            coarse = np.flatnonzero(offsets % 10_000 == 0)
            chosen = coarse[np.argmax(mean[coarse])]
            winning["coarse_constant"] = (
                None,
                dict(
                    midpoint_hz=int(offsets[chosen]),
                    slope_hz_s=0,
                    training_accepted=int(count[chosen]),
                    training_mean=float(mean[chosen]),
                ),
            )
            zero = rounded_indices(np.array([0]))[0]
            winning["zero"] = (
                None,
                dict(
                    midpoint_hz=0,
                    slope_hz_s=0,
                    training_accepted=int(locked[train, zero].sum()),
                    training_mean=float(total[train, zero].mean()),
                ),
            )
        i = int(np.argmax(mean))
        k = int(np.lexsort((mean, count))[-1])
        for name, choice in (("linear", i), ("max_count", k), ("constant", i)):
            if name == "constant" and slope:
                continue
            rank = (int(count[choice]) if name == "max_count" else 0, float(mean[choice]))
            if name not in winning or rank > winning[name][0]:
                winning[name] = (
                    rank,
                    dict(
                        midpoint_hz=int(offsets[choice]),
                        slope_hz_s=int(slope),
                        training_accepted=int(count[choice]),
                        training_mean=float(mean[choice]),
                    ),
                )
    return {name: row for name, (_, row) in winning.items()}


def scores(raw, starts, freqs, refs, off=0, lag=SPS):
    rot = np.exp(-2j * np.pi * freqs[:, None] / RATE * np.arange(len(refs[0]))).astype("complex64")
    p, s = [
        abs((inputs(raw, starts + off + TRIM + shift, ref) * rot[:, None]).sum(axis=-1))
        for shift, ref in zip((0, lag), refs, strict=True)
    ]
    i = np.arange(len(starts))
    j = np.argmax(p + s, axis=1)
    return starts + off + DELAYS[j], p[i, j], s[i, j]


def run(directory):
    pairs, source = read_science(directory)
    raw = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    buf = (directory.parent / "id-analysis" / directory.name / "wide_clock.json").read_bytes()
    archive = json.loads(buf)
    if archive["source"] != source:
        raise ValueError("clock and native refills disagree")
    arc = wide.aperture(RATE, source["center_hz"], 1_325_000_000, 56_000_000, None, None)
    refs = wide.sync_templates(wide.axis_model("X")[1], arc.center_bin, arc.width)
    refs = [r / np.linalg.norm(r) for r in refs]
    ticks = np.arange(len(raw) // TICK)
    original = archive["sync_rows"]
    direct = {int(np.rint(r["sample_index"] / TICK - 0.5)): r for r in original}
    if len(direct) != len(original) or len(ticks) != 150:
        raise ValueError("unexpected number of clocks or duplicate epochs")
    t = (ticks + 0.5) / 750 - 0.1
    fold_number = np.minimum(ticks * 4 // len(ticks), 3)
    folds, rows, controls = [], {}, {}
    for fold in range(4):
        held = fold_number == fold
        train = ~held
        starts, fit = clock_holdout(original, ticks, fold)
        seed = int(np.median([r["cfo_hz"] for k, r in direct.items() if train[k]]))
        ps, ss = spectrum(raw, starts, refs)
        estimates = models(ps, ss, train, t, seed)
        folds.append(dict(fold=fold, **fit, models=estimates))
        for name, model in estimates.items():
            freq = GRID[rounded_indices(model["midpoint_hz"] + t[held] * model["slope_hz_s"])]
            start, p, s = scores(raw, starts[held], freq, refs)
            for j, tick in enumerate(ticks[held]):
                rows.setdefault(name, []).append(
                    dict(
                        tick=int(tick),
                        fold=fold,
                        sample_index=int(start[j]),
                        cfo_hz=int(freq[j]),
                        sync=[float(p[j]), float(s[j])],
                        strict=bool(strict(p[j], s[j])),
                        relaxed=bool(relaxed(p[j], s[j])),
                        archived=tick in direct,
                    )
                )
            nulls = controls.setdefault(name, {})
            for kind, settings in (("wrong_spacing", WRONG_LAGS), ("wrong_time", OFF_TIME)):
                result = nulls.setdefault(
                    kind, dict(strict=0, relaxed=0, trials=0, highest_sum=0.0)
                )
                for offset in settings:
                    shift = 0 if kind == "wrong_spacing" else offset
                    lag = SPS + offset if kind == "wrong_spacing" else SPS
                    _, u, v = scores(raw, starts[held], freq, refs, off=shift, lag=lag)
                    result["strict"] += int(strict(u, v).sum())
                    result["relaxed"] += int(relaxed(u, v).sum())
                    result["trials"] += len(u)
                    result["highest_sum"] = max(result["highest_sum"], float((u + v).max()))
    totals = {
        name: {
            gate: dict(
                count=sum(r[gate] for r in rr),
                added=sum(r[gate] and not r["archived"] for r in rr),
                lost=sum(not r[gate] and r["archived"] for r in rr),
            )
            for gate in ("strict", "relaxed")
        }
        for name, rr in rows.items()
    }
    return dict(
        source=source,
        sync_sha256=hashlib.sha256(buf).hexdigest(),
        grid_step_hz=250,
        native_start_refinement_samples=DELAYS.tolist(),
        wrong_lags_samples=WRONG_LAGS,
        wrong_time_samples=OFF_TIME.tolist(),
        folds=folds,
        rows_by_model=rows,
        controls=controls,
        totals=totals,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("burst", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    out = run(args.burst)
    with args.output.open("x") as f:
        json.dump(out, f, indent=2, allow_nan=False)
        f.write("\n")
