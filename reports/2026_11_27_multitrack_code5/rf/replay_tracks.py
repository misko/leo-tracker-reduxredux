"""Blind multi-mode, power-state-specific Code 5 replay of the frozen 10 MS/s corpus."""

import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from replay_seeds import PERIOD, RATE, REPORTS, ROOT, corpus, pool, scan_decode, sss_vector
from scipy import ndimage


def relay_model(row):
    if row["group"] == "earlier ID":
        name = row["capture"].removeprefix("historical-")
        path = REPORTS / "2026_11_26_codeword_capture/relay-fast/fixed" / (name + ".json")
        model = json.loads(path.read_text())
    else:
        path = Path(row["iq"]).parents[1] / "relay.json"
        (model,) = json.loads(path.read_text())["segments"]
    if model["iq_sha256"] != row["sha256"]:
        raise ValueError("Relay phase belongs to another recording")
    return model


def propose_peaks(seeds, depth):
    """Non-maximum suppression on the 750-Hz timing phase and CFO histogram."""
    t, f, q = seeds[:, :3].T
    counts, fe, pe = np.histogram2d(
        f,
        t % PERIOD,
        bins=(np.arange(-475000, 500001, 50000), np.linspace(0, PERIOD, 513)),
        weights=np.maximum(q - 0.9, 0.02),
    )
    heat = ndimage.gaussian_filter(counts, (1, 4), mode=("nearest", "wrap"))
    for _ in range(depth):
        i, j = np.unravel_index(heat.argmax(), heat.shape)
        if heat[i, j] <= 0:
            return
        yield (fe[i] + fe[i + 1]) / 2, (pe[j] + pe[j + 1]) / 2
        heat[max(0, i - 2) : i + 3, (j + np.arange(-12, 13)) % heat.shape[1]] = 0


def fit_family(seeds, local, fc, phase, propagation_limit):
    """Fit a local frame clock and grow it into neighboring coherent bursts."""
    t, f, q = seeds[:, :3].T
    idx = np.rint((t - phase) / PERIOD)
    in_frequency = abs(f - fc) <= 100000
    selected = local & in_frequency & (abs(t - phase - idx * PERIOD) <= 360)
    for bound in (160, 65, 30):
        if selected.sum() < 8 or np.ptp(idx[selected]) < 7:
            return []
        slope, intercept = np.polyfit(idx[selected], t[selected], 1)
        selected &= abs(t - intercept - idx * slope) < bound
    if selected.sum() < 8 or abs(slope / PERIOD - 1) > 65e-6:
        return []
    # Assign integer frame counters from the fitted clock so crossing the
    # nominal modulo boundary cannot jump an inferred physical frame.
    frame = np.rint((t - intercept) / slope).astype(np.int64)
    keep = in_frequency & (abs(t - intercept - frame * slope) < 35)
    if propagation_limit is not None:
        lo, hi = propagation_limit
        keep &= (t >= lo - 2.7 * RATE) & (t <= hi + 2.7 * RATE)
    selected_ids = np.flatnonzero(keep)
    if not len(selected_ids):
        return []
    # Keep only the best matched sync per frame; distinct opportunities
    # separated by more than a full relay cycle are separate hypotheses.
    order = np.lexsort((-q[selected_ids], frame[selected_ids]))
    sorted_ids = selected_ids[order]
    ids = sorted_ids[np.r_[True, np.diff(frame[sorted_ids]) != 0]]
    splits = np.where(np.diff(t[ids]) > 2.7 * RATE)[0] + 1
    groups = []
    for group in np.split(ids, splits):
        if len(group) < 8 or not local[group].any() or np.ptp(t[group]) < 0.05 * RATE:
            continue
        groups.append((group, frame[group]))
    return groups


def materialize(seeds, group, frame, samples):
    t, f, _ = seeds[group, :3].T
    all_ids = np.arange(frame[0], frame[-1] + 1)
    left = np.searchsorted(frame, all_ids, side="right") - 1
    right = np.searchsorted(frame, all_ids, side="left")
    pos = np.interp(all_ids, frame, t)
    valid = (pos > 100) & (pos + 3450 < samples) & (frame[right] - frame[left] <= 750)
    freq = np.interp(all_ids, frame, ndimage.median_filter(f, 5, mode="nearest"))
    return pos[valid], freq[valid], np.isin(all_ids[valid], frame)


def duplicates(a, b):
    """Compare actual shared RF support; two disjoint visits remain separate."""
    t, f = a[:2]
    u, g = b[:2]
    if len(t) > len(u):
        return duplicates(b, a)
    if not len(t) or t[-1] < u[0] - 75 or t[0] > u[-1] + 75:
        return False
    idx = np.searchsorted(u, t).clip(0, len(u) - 1)
    prev = np.maximum(idx - 1, 0)
    idx = np.where(abs(u[prev] - t) < abs(u[idx] - t), prev, idx)
    return np.mean((abs(u[idx] - t) <= 75) & (abs(g[idx] - f) < 150000)) >= 0.50


def tracks(seeds, samples, state, model):
    """Search whole-dwell and overlapping six-second cells, entirely on sync."""
    labels = scan_decode.relay_states(model, seeds[:, 0] / RATE)
    use = seeds if state == "mixed" else seeds[labels == ("A", "B").index(state)]
    if len(use) < 8:
        return [], {"proposals": len(use), "families": 0, "unique_tested": 0}
    candidates = []
    if state == "mixed":
        # Exact rank-zero timing selection of the earlier experiment, retained
        # separately so changing search depth cannot suppress a known result.
        old = use[use[:, 3] == 0, :3]
        if len(old) >= 8:
            try:
                t, f, seen, detail = pool.timing_track(old, samples)
                candidates.append((t, f, seen, {"nomination": "original_rank0", **detail}))
            except ValueError:
                pass
    entire = np.ones(len(use), bool)
    windows = [(entire, None, 8)]
    for start in np.arange(0, samples / RATE, 3.0):
        lo, hi = start * RATE, (start + 6) * RATE
        windows.append(((use[:, 0] >= lo) & (use[:, 0] < hi), (lo, hi), 4))
    families = {}
    for local, bounds, depth in windows:
        if local.sum() < 8:
            continue
        for fc, phase in propose_peaks(use[local], depth):
            for group, frame in fit_family(use, local, fc, phase, bounds):
                key = group.tobytes()
                if key not in families:
                    families[key] = (group, frame)
    ordered = sorted(families.values(), key=lambda pair: -len(pair[0]))
    for group, frame in ordered:
        if len(candidates) >= 8:
            break
        t, f, seen = materialize(use, group, frame, samples)
        if state != "mixed":
            keep = scan_decode.relay_states(model, t / RATE) == ("A", "B").index(state)
            t, f, seen = t[keep], f[keep], seen[keep]
        if len(t) < 16 or seen.sum() < 8:
            continue
        if any(duplicates((t, f), existing) for existing in candidates):
            continue
        slope, offset = np.polyfit(frame, use[group, 0], 1)
        residual = abs(use[group, 0] - frame * slope - offset)
        detail = dict(
            nomination="time_cfo_peak",
            track_seeds=int(seen.sum()),
            first_seed_s=float(use[group, 0].min() / RATE),
            last_seed_s=float(use[group, 0].max() / RATE),
            seed_linear_residual_p95_us=float(np.percentile(residual, 95) / 10),
            sample_period=float(slope),
            cfo_median=float(np.median(f)),
        )
        candidates.append((t, f, seen, detail))
    return candidates, {
        "proposals": len(use),
        "families": len(families),
        "unique_tested": len(candidates),
    }


def run_capture(row):
    name = row["capture"]
    dest = ROOT / "tracks" / (name + ".json")
    if dest.exists():
        return
    cache = np.load(ROOT / "seeds" / (name + ".npz"))
    if str(cache["sha256"]) != row["sha256"]:
        raise ValueError("Seed digest differs from source receipt")
    model = relay_model(row)
    raw = np.memmap(row["iq"], dtype="<i2", mode="r").reshape(-1, 2)
    if len(raw) != int(cache["samples"]):
        raise ValueError("Invalid sample count")
    sss = sss_vector()
    result = dict(
        capture=name,
        iq_sha256=row["sha256"],
        duration_s=len(raw) / RATE,
        relay_status=model["status"],
        searches={},
        tracks=[],
    )
    for state in ("B", "A", "mixed"):
        candidates, counts = tracks(cache["seeds"], len(raw), state, model)
        result["searches"][state] = counts
        for ordinal, (t, f, seen, detail) in enumerate(candidates):
            if len(t) < 16:
                continue
            z, wrong, q = pool.extract(raw, t, f, sss)
            off, _, _ = pool.extract(raw, t + 3200, f, sss)
            null, _, _ = pool.extract(raw, t, f, sss, phase_null=True)
            evidence = scan_decode.full_fit(z, q, wrong, off, null)
            token = f"{state}-{ordinal}"
            decision = evidence["decision"]
            info = dict(
                id=token,
                search_state=state,
                first_epoch_s=float(t[0] / RATE),
                last_epoch_s=float(t[-1] / RATE),
                epochs=len(t),
                anchor_epochs=int(seen.sum()),
                **detail,
                decision=decision,
                fits=evidence["fits"],
            )
            if decision["number"] is not None:
                path = dest.parent / (name + "-" + token + ".npz")
                np.savez_compressed(path, time=t, cfo=f, seed=seen, quality=q)
                info["epoch_cache"] = str(path)
            result["tracks"].append(info)
    tmp = dest.with_suffix(".partial")
    tmp.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    os.replace(tmp, dest)
    print(
        name,
        "tracks",
        len(result["tracks"]),
        "positive",
        [
            (t["id"], t["decision"]["number"])
            for t in result["tracks"]
            if t["decision"]["number"] is not None
        ],
        flush=True,
    )


if __name__ == "__main__":
    import time

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture")
    p.add_argument("--workers", type=int, default=8)
    args = p.parse_args()
    (ROOT / "tracks").mkdir(parents=True, exist_ok=True)
    rows = corpus()
    if args.capture:
        run_capture(next(r for r in rows if r["capture"] == args.capture))
    else:

        def dispatch(name):
            subprocess.run([sys.executable, __file__, "--capture", name], check=True)

        with ThreadPoolExecutor(args.workers) as executor:
            waiting = {r["capture"] for r in rows}
            jobs = []
            while waiting:
                available = [
                    name for name in sorted(waiting) if (ROOT / "seeds" / (name + ".npz")).exists()
                ]
                for name in available:
                    jobs.append(executor.submit(dispatch, name))
                    waiting.remove(name)
                if waiting:
                    time.sleep(2)
            for job in jobs:
                job.result()
