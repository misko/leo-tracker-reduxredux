"""Screen every native sample at three CFOs, then refine representative native DMA blocks."""

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import narrow_directory as nd
import numpy as np
import ten_msps as ten
from scipy import io, ndimage


def fold(scores, rate, hz, floor, return_phase=False):
    period = rate / hz
    reps = int(len(scores) // period) - 1
    size = int(period)
    phase = np.zeros(size, np.float32)
    for j in range(reps):
        start = round(j * period)
        phase += np.maximum(0, scores[start : start + size] - floor)
    return int(np.argmax(phase)) if return_phase else float(phase.max() / reps)


def screen(data, rate, refs, candidate_gate=None):
    length = len(refs[0][0])
    power = np.r_[0.0, np.cumsum(abs(data) ** 2, dtype=np.float64)]
    inverse = 1 / np.sqrt(np.maximum(power[length:] - power[:-length], 1e-20))
    slot = round(4.4e-6 * rate)
    best = np.zeros(len(inverse) - slot, dtype=np.float32)
    if candidate_gate is not None:
        cfo_index = np.zeros(len(best), dtype=np.int8)
    for fi, templates in enumerate(refs):
        scores = [abs(np.correlate(data, t, "valid")) for t in templates]
        joint = scores[0][:-slot] * inverse[:-slot] + scores[1][slot:] * inverse[slot:]
        if candidate_gate is not None:
            cfo_index[joint > best] = fi
        np.maximum(best, joint, out=best)
    floor = float(np.quantile(best[::48], 0.98))
    smooth = ndimage.maximum_filter1d(best, 3)
    if candidate_gate is not None:
        phase = fold(smooth, rate, 750, floor, return_phase=True)
        candidates = []
        for j in range(1 + int(len(best) / (rate / 750))):
            nominal = phase + round(j * rate / 750)
            if nominal + 3 >= len(best):
                break
            lower = max(0, nominal - 3)
            idx = lower + int(np.argmax(best[lower : nominal + 4]))
            if best[idx] >= candidate_gate:
                candidates.append((idx, (-250_000, 0, 250_000)[cfo_index[idx]]))
        return candidates
    return [fold(smooth, rate, 750, floor), fold(smooth, rate, 737, floor), float(best.max())]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("target")
    p.add_argument("sss", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    receipt = json.loads((a.root / "receipt.json").read_text())
    (entry,) = [v for v in receipt["captures"] if v["target"] == a.target]
    rate = entry["readback"]["rate"]
    width = entry["readback"]["width"]
    center = entry["bin"]
    starts = entry["samples_per_block"]
    nblocks = entry["planned_blocks"]
    path = a.root / entry["file"]
    if not entry.get("complete") or path.stat().st_size != 4 * starts * nblocks:
        raise ValueError("wait for the completed native dwell")
    sss = io.loadmat(a.sss)["sssVecFull"].ravel()
    refs = [r[:: nd.RATE // rate] for r in nd.sync_templates(sss, center, width)]
    refs = [
        [
            np.ascontiguousarray(
                t * np.exp(2j * np.pi * f * np.arange(len(t)) / rate) / np.linalg.norm(t),
                dtype=np.complex64,
            )
            for t in refs
        ]
        for f in (-250000, 0, 250000)
    ]
    raw = np.memmap(path, dtype="<i2", mode="r").reshape(nblocks, starts, 2)

    def read(index):
        return raw[index, :, 0].astype("float32") + 1j * raw[index, :, 1].astype("float32")

    blocks = []
    for j in range(nblocks):
        blocks.append(screen(read(j), rate, refs))
    scores = np.asarray(blocks)
    diff = scores[:, 0] - scores[:, 1]
    # Hold a distributed set of independent windows alongside the period-ranked targets.
    targets = np.unique(np.r_[np.argsort(diff)[-10:], np.linspace(0, nblocks - 1, 10, dtype=int)])
    cfg = SimpleNamespace(
        rate=rate,
        input_offset=entry["offset_from_zero"],
        center_bin=center,
        bandwidth=width,
        guard=100000,
        cfo_span=400000,
        cfo_step=100000,
        score_gate=1.15,
    )
    refined = []
    for j in targets:
        result = ten.analyse(read(j), sss, cfg)
        refined.append({"block": int(j), "period_score": float(diff[j]), **result})
    report = {
        "file": entry["file"],
        "sha256": entry["sha256"],
        "sample_rate": rate,
        "width": width,
        "bin": center,
        "screen_cfo_hz": [-250000, 0, 250000],
        "screen_period_hz": [750, 737],
        "screen_blocks": nblocks,
        "samples_per_block": starts,
        "screen_seconds": starts * nblocks / rate,
        "matched_timing_origin": "within block; templates do not cross DMA boundaries",
        "cadence_win_count": int((diff > 0).sum()),
        "median_period_scores": np.median(scores[:, :2], axis=0).tolist(),
        "maximum_period_scores": scores[:, :2].max(axis=0).tolist(),
        "median_score_difference": float(np.median(diff)),
        "refined_seconds": len(targets) * starts / rate,
        "blocks": refined,
    }
    a.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
