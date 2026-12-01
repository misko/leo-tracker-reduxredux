"""Measure four adjacent held bits after freezing the independently fitted low-15 value."""

import argparse
import json
from pathlib import Path

import narrow_directory as nd
import numpy as np
import pooled_id as pool
import ten_msps as ten
from scipy import io


def read_extra(z, cfo, quality, number, *, first_group_size=None):
    indices = np.arange(30)
    grid = nd.DATA[228 + 8 * 24 + indices]
    obs = z[:, np.searchsorted(pool.PHYSICAL_BINS, grid)]
    pn = nd.pn15()[(21465 + ((8 * 24 + indices) ^ 7)) % 32767]
    obs = obs * (1 - 2 * pn.astype(int))
    fit = np.r_[pool.TRAIN, np.arange(11, 26)]
    signs = np.r_[pool.MARKER_SIGNS[pool.TRAIN], 1 - 2 * ((number >> np.arange(15)) & 1)]
    phase = obs[:, fit] @ signs
    held = (obs[:, 26:30] * (phase.conj() / np.maximum(abs(phase), 1e-20))[:, None]).real
    usable = (abs((grid[None, 26:30] + 71) * nd.SPACING + cfo[:, None]) + 75000) <= 3.9e6
    out = []
    groups = 2 if first_group_size is None else [first_group_size]
    for selection in np.array_split(np.arange(len(z)), groups):
        estimates = []
        for j in range(4):
            test = selection[usable[selection, j]]
            if not len(test):
                estimates.append(None)
                continue
            av = float(held[test, j].mean())
            weights = np.maximum(quality[test] - 0.3, 0) ** 2
            w = float(np.average(held[test, j], weights=np.maximum(weights, 1e-10)))
            estimates.append(
                {
                    "record_bit": 26 + j,
                    "epochs": len(test),
                    "bit": int(av < 0),
                    "sync_weighted_bit": int(w < 0),
                    "signed_mean": av,
                    "sync_weighted_signed_mean": w,
                }
            )
        out.append(estimates)
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("iq", "sss", "seeds", "decision", "output"):
        p.add_argument(arg, type=Path)
    p.add_argument("--ut", action="store_true")
    a = p.parse_args()
    decision = json.loads(a.decision.read_text())
    if decision["status"] != "conditional_rf_candidate":
        p.error("an accepted pre-existing RF decision is required")
    ss = json.loads(a.seeds.read_text())
    sss = io.loadmat(a.sss)["sssVecFull"].ravel()
    if a.ut:
        raw, sha = ten.render_ut(a.iq, -71, 10_000_000, 8_000_000)
    else:
        raw = np.memmap(a.iq, dtype="<i2", mode="r").reshape(-1, 2)
        log = json.loads((a.iq.parent / "receipt.json").read_text())
        (sha,) = [r["sha256"] for r in log["captures"] if r["file"] == a.iq.name]
    if sha != ss["sha256"] or len(raw) != ss["samples"]:
        p.error("sync seeds and IQ differ")
    t, f, _, _ = pool.timing_track(ss["sample_cfo_joint"], len(raw))
    z, _, q = pool.extract(raw, t, f, sss)
    out = {
        "iq_sha256": sha,
        "frozen_low15": decision["number"],
        "held_prefix_extensions": read_extra(z, f, q, decision["number"]),
    }
    a.output.write_text(json.dumps(out, indent=2) + "\n")
