"""Cache blind PSS/SSS proposals from up to four folded phases per native DMA block."""

import argparse
import csv
import hashlib
import importlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from scipy import ndimage

from leo.analysis.starlink.position_probe import axis_model

REPORTS = Path(__file__).resolve().parents[2]
RECEIVER = REPORTS / "2026_11_26_codeword_capture" / "code5"
sys.path.insert(0, str(RECEIVER))

dwell_id = importlib.import_module("dwell_id")
nd = importlib.import_module("narrow_directory")
ten = importlib.import_module("ten_msps")
pool = importlib.import_module("pooled_id")
scan_decode = importlib.import_module("scan_decode")

ROOT = Path(
    os.environ.get("LEO_MULTITRACK_REPLAY_ROOT", "/srv/bulk/leo/research/20261127-multitrack-code5")
)
AUDIT = REPORTS / "2026_11_27_10msps_id_review/capture-audit.csv"
RATE = 10_000_000
WIDTH = 8_000_000
CENTER = -71
CFO = [-250000, 0, 250000]
PERIOD = RATE / 750


def corpus():
    with AUDIT.open() as stream:
        return [row for row in csv.DictReader(stream) if row["group"] != "earlier H1"]


def sss_vector():
    """Return the embedded UT sssVecFull reference in the legacy reader's precision."""
    return axis_model("X")[1].astype(np.complex128)


def separated_phases(folded, depth=4, gap=18):
    """Circular suppression keeps the strongest sample of each folded timing peak."""
    scores = folded.copy()
    answer = []
    for _ in range(depth):
        peak = int(scores.argmax())
        if scores[peak] <= 0:
            break
        answer.append(peak)
        scores[(peak + np.arange(-gap, gap + 1)) % len(scores)] = -1
    return answer


def screen(data, banks):
    length = len(banks[0][0])
    power = np.r_[0.0, np.cumsum(abs(data) ** 2, dtype=np.float64)]
    inverse = 1 / np.sqrt(np.maximum(power[length:] - power[:-length], 1e-20))
    slot = round(4.4e-6 * RATE)
    best = np.zeros(len(inverse) - slot, dtype=np.float32)
    cfo_index = np.zeros(len(best), dtype=np.int8)
    for fi, templates in enumerate(banks):
        a, b = [abs(np.correlate(data, t, "valid")) for t in templates]
        joint = a[:-slot] * inverse[:-slot] + b[slot:] * inverse[slot:]
        cfo_index[joint > best] = fi
        np.maximum(best, joint, out=best)
    floor = np.quantile(best[::48], 0.98)
    smooth = ndimage.maximum_filter1d(best, 3)
    folded = np.zeros(int(PERIOD), dtype="float32")
    for j in range(int(len(smooth) // PERIOD) - 1):
        start = round(j * PERIOD)
        folded += np.maximum(0, smooth[start : start + len(folded)] - floor)
    for rank, phase in enumerate(separated_phases(folded)):
        for j in range(1 + int(len(best) / PERIOD)):
            nominal = phase + round(j * PERIOD)
            if nominal + 3 >= len(best):
                break
            left = max(0, nominal - 3)
            idx = left + int(np.argmax(best[left : nominal + 4]))
            if best[idx] >= 0.90:
                yield idx, CFO[cfo_index[idx]], rank


def process(row):
    dest = ROOT / "seeds" / (row["capture"] + ".npz")
    if dest.exists():
        return
    refs = nd.sync_templates(sss_vector(), CENTER, WIDTH)
    fine = [r[::4] for r in refs]
    native = [r[:: nd.RATE // RATE] for r in refs]
    banks = [
        [
            np.ascontiguousarray(
                t * np.exp(2j * np.pi * f * np.arange(len(t)) / RATE) / np.linalg.norm(t),
                dtype=np.complex64,
            )
            for t in native
        ]
        for f in CFO
    ]
    raw = np.memmap(row["iq"], dtype="<i2", mode="r").reshape(-1, 2)
    receipt = json.loads(Path(row["receipt"]).read_text())
    (c,) = [c for c in receipt["captures"] if c["file"] == Path(row["iq"]).name]
    block = c["samples_per_block"]
    digest = hashlib.sha256()
    proposals = []
    for start in range(0, len(raw), block):
        chunk = raw[start : start + block]
        digest.update(chunk)
        x = chunk[:, 0].astype("float32") + 1j * chunk[:, 1].astype("float32")
        for index, cfo, rank in screen(x, banks):
            left = index - 62
            if left < 0 or left + 256 > len(x):
                continue
            win = nd.convert(x[left : left + 256], RATE, 0, WIDTH)[::4]
            pos, freq, quality = dwell_id.refine(win, 90, cfo, fine)
            proposals.append([start + left + pos * RATE / ten.RATE, freq, quality, rank])
    if digest.hexdigest() != row["sha256"]:
        raise ValueError("IQ differs from capture manifest")
    tmp = dest.with_suffix(".partial.npz")
    np.savez_compressed(
        tmp,
        seeds=np.array(proposals, dtype="float64").reshape(-1, 4),
        sha256=row["sha256"],
        samples=len(raw),
    )
    os.replace(tmp, dest)
    print(row["capture"], len(proposals), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workers", type=int, default=14)
    p.add_argument("--capture")
    args = p.parse_args()
    (ROOT / "seeds").mkdir(parents=True, exist_ok=True)
    rows = corpus()
    priority = {"20261127T053500Z-scheduled", "historical-e-ch2-id10", "20261127T140000Z-scheduled"}
    rows.sort(key=lambda r: r["capture"] not in priority)
    if args.capture:
        process(next(row for row in rows if row["capture"] == args.capture))
    else:

        def dispatch(row):
            subprocess.run([sys.executable, __file__, "--capture", row["capture"]], check=True)

        with ThreadPoolExecutor(args.workers) as pool:
            list(pool.map(dispatch, rows))
