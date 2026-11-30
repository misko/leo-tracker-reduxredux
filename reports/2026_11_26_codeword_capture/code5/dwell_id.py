"""Read slot-2 number candidates at the strongest blind 750 Hz phase within every DMA block."""

import argparse
import json
from collections import Counter
from pathlib import Path

import dwell_screen as ds
import narrow_directory as nd
import numpy as np
import ten_msps as ten
from scipy import io


def refine(iq, pos, cfo, refs):
    n = len(refs[0])
    dt = np.arange(-4, 5)
    times = pos + ten.TRIM + dt[:, None] + np.arange(n)
    trials = cfo + np.arange(-6, 7) * 25000
    rot = np.exp(-2j * np.pi * trials[:, None] * np.arange(n) / ten.RATE)
    score = np.zeros((len(dt), len(trials)))
    for slot, ref in enumerate(refs):
        part = iq[times + slot * ten.SLOT]
        cross = (part * ref.conj()) @ rot.T
        score += abs(cross) / np.maximum(
            np.linalg.norm(part, axis=1)[:, None] * np.linalg.norm(ref), 1e-12
        )
    i, j = np.unravel_index(np.argmax(score), score.shape)
    return int(pos + dt[i]), float(trials[j]), float(score[i, j])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("iq", type=Path)
    p.add_argument("sss", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--render-ut", action="store_true")
    p.add_argument("--sync-seeds-output", type=Path, help="save timing-only PSS/SSS refinements")
    p.add_argument("--ut-rate", type=int, choices=(5_000_000, 10_000_000), default=10_000_000)
    p.add_argument("--ut-center", type=int, default=-71)
    p.add_argument("--ut-width", type=int, default=8_000_000)
    a = p.parse_args()
    if a.render_ut:
        rate, width, center = a.ut_rate, a.ut_width, a.ut_center
        raw, sha = ten.render_ut(a.iq, center, rate, width)
        block = len(raw) // 2
        raw = raw.reshape(2, block)
    else:
        receipt = json.loads((a.iq.parent / "receipt.json").read_text())
        (entry,) = [r for r in receipt["captures"] if r["file"] == a.iq.name]
        rate, width, center = entry["readback"]["rate"], entry["readback"]["width"], entry["bin"]
        if not entry.get("complete") or rate not in (5_000_000, 10_000_000):
            p.error("expected a completed 5 or 10 MS/s ID dwell")
        block = entry["samples_per_block"]
        sha = entry["sha256"]
        raw = np.memmap(a.iq, mode="r", dtype="<i2").reshape(-1, block, 2)
    sss = io.loadmat(a.sss)["sssVecFull"].ravel()
    pn = nd.pn15()
    refs = nd.sync_templates(sss, center, width)
    native = [r[:: nd.RATE // rate] for r in refs]
    cfo_refs = [
        [
            np.ascontiguousarray(
                t * np.exp(2j * np.pi * f * np.arange(len(t)) / rate) / np.linalg.norm(t),
                dtype=np.complex64,
            )
            for t in native
        ]
        for f in (-250000, 0, 250000)
    ]
    fine_refs = [r[::4] for r in refs]
    counts = {j: Counter() for j in (0, -8, -2, -1, 1, 2, 8)}
    scanned = 0
    max_axis = 0
    bpsk = 0
    hits = []
    seeds = []
    for n, row in enumerate(raw):
        data = (
            row if a.render_ut else row[:, 0].astype("float32") + 1j * row[:, 1].astype("float32")
        )
        candidates = ds.screen(data, rate, cfo_refs, candidate_gate=0.90)
        for index, cfo in candidates:
            # The native reference starts at 0.2 us after the frame start.
            left = index - round(6.2e-6 * rate)
            window = round(25.6e-6 * rate)
            if left < 0 or left + window > len(data):
                continue
            iq = nd.convert(data[left : left + window], rate, 0, width)[::4]
            start, cfo, quality = refine(iq, 90, cfo, fine_refs)
            if a.sync_seeds_output:
                seeds.append([n * block + left + start * rate / ten.RATE, cfo, quality])
            sub = ten.equalize(iq, start, cfo, sss, center, width, 100_000, pn)
            if sub is None:
                continue
            _, values = sub
            axis = float(abs(np.mean((values / np.maximum(abs(values), 1e-20)) ** 2)))
            max_axis = max(axis, max_axis)
            scanned += 1
            if axis < 0.6:
                continue
            bpsk += 1
            for shift, table in counts.items():
                for length, mask, value, anchor in ten.reads(sub, pn, shift):
                    if mask != 32767:
                        continue
                    table[length, value] += 1
                    if shift == 0:
                        hits.append(
                            {
                                "block": n,
                                "native_sample_estimate": index - round(0.2e-6 * rate),
                                "cfo": cfo,
                                "sync": quality,
                                "axis": axis,
                                "length": length,
                                "number": value,
                                "anchor_bits": anchor,
                            }
                        )
    report = {
        "source_sha256": sha,
        "rate": rate,
        "center_bin": center,
        "bandwidth": width,
        "blocks": len(raw),
        "samples_per_block": block,
        "duration_s": len(raw) * block / rate,
        "coarse_gate": 0.90,
        "refined_candidates": scanned,
        "bpsk_axis_above_0p60": bpsk,
        "max_bpsk_axis": max_axis,
        "full_number_hits": hits,
        "counts_per_shift": {
            str(s): [
                {"length": length, "number": v, "count": c} for (length, v), c in t.most_common()
            ]
            for s, t in counts.items()
        },
    }
    a.output.write_text(json.dumps(report, indent=2) + "\n")
    if a.sync_seeds_output:
        a.sync_seeds_output.write_text(
            json.dumps(
                {
                    "sha256": sha,
                    "rate": rate,
                    "samples": block * len(raw),
                    "sample_cfo_joint": seeds,
                }
            )
            + "\n"
        )


if __name__ == "__main__":
    main()
