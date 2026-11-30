"""Independent sub-second PSS/SSS integration inside each guarded relay B interval."""

import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import replay_seeds as rs
from replay_seeds import nd, pool, scan_decode
from replay_tracks import relay_model

CHUNK_FRAMES = 12
PHASE_STEP = 3
SLOPES = np.arange(-40, 41, 1, dtype=float) * 1e-6
MIN_FRAMES = 120


def intervals(model, samples, state):
    if model["status"] != "qualified":
        return []
    period = model["period_s"]
    edge = model["first_state0_edge_s"]
    guard = model["edge_guard_s"]
    end = min(samples / rs.RATE, model["end_s"])
    start = max(0.0, model.get("local_start_s", 0.0))
    windows = []
    for k in range(int(np.floor(-edge / period)) - 2, int(np.ceil((end - edge) / period)) + 1):
        a = edge + (k + state / 2) * period
        lo = max(start, a + guard)
        hi = min(end, a + period / 2 - guard)
        if hi > lo:
            windows.append((int(np.ceil(lo * rs.RATE)), int(np.floor(hi * rs.RATE))))
    return windows


def sync_score(x, banks):
    n = len(banks[0][0])
    power = np.r_[0.0, np.cumsum(abs(x) ** 2, dtype=np.float64)]
    inv = 1 / np.sqrt(np.maximum(power[n:] - power[:-n], 1e-20))
    delta = round(4.4e-6 * rs.RATE)
    best = np.zeros(len(inv) - delta, dtype=np.float32)
    for a, b in banks:
        p = abs(np.correlate(x, a, "valid"))[:-delta] * inv[:-delta]
        s = abs(np.correlate(x, b, "valid"))[delta:] * inv[delta:]
        np.maximum(best, p + s, out=best)
    return best


def chunk_profiles(raw, lo, hi, banks):
    # Each chunk averages 12 full 750 Hz periods at native sample indices.
    stop = int((hi - lo - 128) / rs.PERIOD)
    starts = np.rint(np.arange(stop + 1) * rs.PERIOD).astype(np.int64)
    width = int(rs.PERIOD) // PHASE_STEP
    sample_offsets = np.arange(width * PHASE_STEP)
    profiles = []
    for k in range(0, stop - CHUNK_FRAMES + 1, CHUNK_FRAMES):
        start = starts[k]
        span = starts[k + CHUNK_FRAMES] - start + 128
        part = raw[lo + start : lo + start + span]
        x = part[:, 0].astype("float32") + 1j * part[:, 1].astype("float32")
        scores = sync_score(x, banks)
        samples = (starts[k : k + CHUNK_FRAMES] - start)[:, None] + sample_offsets
        profile = scores[samples].mean(axis=0).reshape(width, PHASE_STEP).mean(axis=1)
        profiles.append(profile)
    return np.asarray(profiles)


def folded(profiles, shifts):
    # Split complete, alternating groups of 12 frames; neither half supplies
    # samples to the other. Each is normalized at each tested clock slope.
    nbin = profiles.shape[1]
    profiles = np.concatenate([profiles, profiles], axis=1)
    all_scores = []
    for delta in shifts:
        a, b = np.zeros((2, nbin), dtype="float32")
        for i, offset in enumerate(delta):
            start = offset % nbin
            if i % 2:
                b += profiles[i, start : start + nbin]
            else:
                a += profiles[i, start : start + nbin]
        a = (a - a.mean()) / max(float(a.std()), 1e-12)
        b = (b - b.mean()) / max(float(b.std()), 1e-12)
        all_scores.append(np.minimum(a, b))
    return np.stack(all_scores)


def detections(profiles, seed):
    frames = (np.arange(len(profiles)) + 0.5) * CHUNK_FRAMES
    shifts = np.rint(SLOPES[:, None] * rs.PERIOD * frames / PHASE_STEP).astype(int)
    real = folded(profiles, shifts)
    rng = np.random.default_rng(seed)
    null = folded(profiles, shifts + rng.integers(0, profiles.shape[1], size=len(profiles)))
    null_max = float(null.max())
    found = []
    # The weaker independent fold must clear five standard deviations AND
    # exceed a whole-search independently phase-scrambled maximum by one.
    for _ in range(3):
        s, p = np.unravel_index(real.argmax(), real.shape)
        z = float(real[s, p])
        if z < max(5.0, null_max + 1):
            break
        found.append((int(p), int(s), z))
        # Offset is at the start of the interval. Mask all drift trials for
        # the same phase neighborhood (up to 40 ppm across one B interval).
        real[:, (p + np.arange(-80, 81)) % real.shape[1]] = -np.inf
    return found, null_max


def refine_sync(raw, nominal, native):
    # Select CFO and residual timing on stacked sync symbols only. Freeze them
    # before accessing Code 5, and retain joint/PSS/SSS coherence diagnostics.
    n = len(native[0])
    cfo = np.arange(-450000, 450001, 25000)
    offsets = np.arange(-7, 8)
    corrections = np.exp(-2j * np.pi * np.arange(n)[:, None] * cfo / rs.RATE).astype("complex64")
    rx = np.rint(nominal).astype(np.int64)[:, None, None] + offsets[None, :, None] + np.arange(n)
    total = np.zeros((2, len(offsets), len(cfo)))
    for slot, ref in enumerate(native):
        for start in range(0, len(rx), 64):
            part = raw[rx[start : start + 64] + round(slot * 4.4e-6 * rs.RATE)]
            x = part[:, :, :, 0].astype("float32") + 1j * part[:, :, :, 1].astype("float32")
            product = (x * ref.conj()) @ corrections
            normalized = abs(product) / np.maximum(
                np.linalg.norm(x, axis=2)[:, :, None] * np.linalg.norm(ref), 1e-12
            )
            total[slot] += np.sum(normalized, axis=0)
    total /= len(rx)
    i, j = np.unravel_index(total.sum(axis=0).argmax(), total[0].shape)
    return nominal + offsets[i] - 2, np.full(len(rx), cfo[j]), total[:, i, j].tolist()


def process(row, state, mode):
    name = row["capture"]
    suffix = mode
    output = rs.ROOT / "deep-relay" / (name + "-" + suffix + ".json")
    if output.exists():
        return
    model = relay_model(row)
    raw = np.memmap(row["iq"], dtype="<i2", mode="r").reshape(-1, 2)
    sss = rs.sss_vector()
    native = [r[:: nd.RATE // rs.RATE] for r in nd.sync_templates(sss, rs.CENTER, rs.WIDTH)]
    banks = [
        [
            np.ascontiguousarray(
                t * np.exp(2j * np.pi * f * np.arange(len(t)) / rs.RATE) / np.linalg.norm(t),
                dtype=np.complex64,
            )
            for t in native
        ]
        for f in rs.CFO
    ]
    report = dict(
        capture=name, search_state=suffix, iq_sha256=row["sha256"], intervals=[], tracks=[]
    )
    if state is None:
        width = round(0.75 * rs.RATE)
        windows = (
            []
            if model["status"] == "qualified"
            else [(i, min(i + width, len(raw))) for i in range(0, len(raw), width)]
        )
    else:
        windows = intervals(model, len(raw), state)
    if mode == "A-control":
        windows = [w for i, w in enumerate(windows) if i in (1, 5, 10)]
    elif mode == "A-remaining":
        windows = [w for i, w in enumerate(windows) if i not in (1, 5, 10)]
    for index, (lo, hi) in enumerate(windows):
        interval = dict(start_sample=lo, end_sample=hi)
        report["intervals"].append(interval)
        if hi - lo < (MIN_FRAMES + 1) * rs.PERIOD:
            interval["reason"] = "short edge interval"
            continue
        profiles = chunk_profiles(raw, lo, hi, banks)
        hits, null = detections(profiles, index + 8475)
        interval.update(
            integrated_frames=len(profiles) * CHUNK_FRAMES, null_max_z=null, sync_peaks=len(hits)
        )
        for nth, (p, s, z) in enumerate(hits):
            period = rs.PERIOD * (1 + SLOPES[s])
            t = lo + (p + 0.5) * PHASE_STEP + np.arange(len(profiles) * CHUNK_FRAMES) * period
            select = (t > lo + 100) & (t < hi - 3500)
            t, f, sync = refine_sync(raw, t[select], native)
            data, wrong, q = pool.extract(raw, t, f, sss)
            off, _, _ = pool.extract(raw, t + 3200, f, sss)
            nullz, _, _ = pool.extract(raw, t, f, sss, phase_null=True)
            evidence = scan_decode.full_fit(data, q, wrong, off, nullz)
            token = f"{suffix}-deep-{index}-{nth}"
            track = dict(
                id=token,
                search_state="unknown" if state is None else ("A", "B")[state],
                first_epoch_s=float(t[0] / rs.RATE),
                last_epoch_s=float(t[-1] / rs.RATE),
                epochs=len(t),
                cfo_median=float(f[0]),
                sync_min_half_z=z,
                scramble_search_max_z=null,
                sync_mean_pss_sss=sync,
                **evidence,
            )
            if evidence["decision"]["number"] is not None:
                path = output.parent / (name + "-" + token + ".npz")
                np.savez_compressed(path, time=t, cfo=f, quality=q)
                track["epoch_cache"] = str(path)
            report["tracks"].append(track)
    tmp = output.with_suffix(".partial")
    tmp.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    os.replace(tmp, output)
    print(name, suffix, len(windows), len(report["tracks"]), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capture")
    p.add_argument("--workers", type=int, default=12)
    p.add_argument(
        "--control", action="store_true", help="Also replay three predetermined A intervals"
    )
    p.add_argument(
        "--complete", action="store_true", help="Remaining A intervals and unlabeled recordings"
    )
    args = p.parse_args()
    (rs.ROOT / "deep-relay").mkdir(exist_ok=True)
    rows = rs.corpus()
    if args.capture:
        row = next(x for x in rows if x["capture"] == args.capture)
        if args.complete:
            process(row, 0, "A-remaining")
            process(row, None, "unknown")
        else:
            process(row, 1, "B")
            if args.control:
                process(row, 0, "A-control")
    else:

        def dispatch(row):
            subprocess.run(
                [
                    sys.executable,
                    __file__,
                    "--capture",
                    row["capture"],
                    "--complete" if args.complete else "--control",
                ],
                check=True,
            )

        with ThreadPoolExecutor(args.workers) as executor:
            list(executor.map(dispatch, rows))
