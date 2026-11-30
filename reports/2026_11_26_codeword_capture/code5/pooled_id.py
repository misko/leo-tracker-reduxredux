"""Chronological held-out marker and ID checks on a sync-only orbital downlink timing track."""

import argparse
import hashlib
import json
from functools import lru_cache
from pathlib import Path

import narrow_directory as nd
import numpy as np
import ten_msps as ten
from scipy import fft, io, ndimage, signal

TRAIN = np.array([0, 2, 3, 5, 6, 8, 10])
HELD = np.array([1, 4, 7, 9])
MARKER_SIGNS = 1 - 2 * ((nd.MARKER >> np.arange(11)) & 1)
PHYSICAL_BINS = np.arange(-87, -54)
SPP = 10e6 / 750


def timing_track(seeds, n_samples):
    # Mode selection and track fitting consume sync coordinates and scores only.
    time, cfo, quality = np.asarray(seeds).T
    freq_bins = np.arange(-475000, 500001, 50000)
    phase_bins = np.linspace(0, SPP, 513)
    hist, _, _ = np.histogram2d(
        cfo, time % SPP, bins=(freq_bins, phase_bins), weights=np.maximum(quality - 0.9, 0.02)
    )
    heat = ndimage.gaussian_filter(hist, (1.0, 4.0), mode=("nearest", "wrap"))
    fi, pi = np.unravel_index(heat.argmax(), heat.shape)
    fc = (freq_bins[fi] + freq_bins[fi + 1]) / 2
    phase = (phase_bins[pi] + phase_bins[pi + 1]) / 2
    idx = np.rint((time - phase) / SPP).astype(int)
    mask = (abs(cfo - fc) <= 100000) & (abs(time - phase - idx * SPP) <= 360)
    for bound in (160, 65, 30):
        if mask.sum() < 8:
            raise ValueError("too few PSS/SSS seed epochs for a timing track")
        slope, offset = np.polyfit(idx[mask], time[mask], 1)
        mask &= abs(time - offset - idx * slope) < bound
    if mask.sum() < 8:
        raise ValueError("too few consistent PSS/SSS seeds")
    # If two detector hits land in one physical frame, preserve the stronger sync.
    selected = {}
    for i in np.where(mask)[0]:
        if idx[i] not in selected or quality[i] > quality[selected[idx[i]]]:
            selected[idx[i]] = i
    frame_ids = np.array(sorted(selected))
    indices = np.array([selected[j] for j in frame_ids])
    all_ids = np.arange(frame_ids[0], frame_ids[-1] + 1)
    pos = np.interp(all_ids, frame_ids, time[indices])
    valid = (pos > 100) & (pos + 3450 < n_samples)
    # Do not bridge more than one second without a sync anchor.
    left = np.searchsorted(frame_ids, all_ids, side="right") - 1
    right = np.searchsorted(frame_ids, all_ids, side="left")
    valid &= frame_ids[right] - frame_ids[left] <= 750
    cf = np.interp(all_ids, frame_ids, ndimage.median_filter(cfo[indices], 5, mode="nearest"))
    detail = {
        "all_sync_seeds": len(seeds),
        "track_seeds": len(indices),
        "min_seed_joint": float(quality[indices].min()),
        "sample_period": float(slope),
        "cfo_median": float(np.median(cf)),
        "seed_linear_residual_p95_us": float(
            np.percentile(abs(time[indices] - offset - slope * frame_ids), 95) / 10
        ),
        "first_seed_s": float(time[indices[0]] / 1e7),
        "last_seed_s": float(time[indices[-1]] / 1e7),
    }
    return pos[valid], cf[valid], np.isin(all_ids[valid], frame_ids), detail


def extract(raw, epochs, cfos, sss, phase_null=False, *, bandwidth=8_000_000):
    refs = [r[::4] for r in nd.sync_templates(sss, -71, bandwidth)]
    bins = (PHYSICAL_BINS + 71) % 64
    pn = nd.pn15()
    rx = nd.resource_phase(PHYSICAL_BINS, pn)
    output = []
    wrong = []
    quality = []
    rng = np.random.default_rng(20261126)
    n = np.arange(len(refs[0]))
    offsets = np.arange(-5, 6)
    cfo_grid = np.arange(-75000, 75001, 25000)
    tap = signal.firwin(145, bandwidth / 2, fs=30e6, window=("kaiser", 8.6)).astype("float32")
    for lo in range(0, len(epochs), 128):
        times = epochs[lo : lo + 128]
        center = np.rint(times).astype(int)
        v = raw[center[:, None] + np.arange(-40, 235)]
        if v.ndim == 3:
            v = v[:, :, 0].astype("float32") + 1j * v[:, :, 1].astype("float32")
        if phase_null:
            v = fft.ifft(fft.fft(v, axis=1) * np.exp(2j * np.pi * rng.random(v.shape)), axis=1)
        iq = signal.resample_poly(v, 3, 2, axis=1, window=tap)
        roi = (60 + np.rint(1.5 * (times - center))).astype(int)
        trials = cfos[lo : lo + len(times), None] + cfo_grid
        rot = np.exp(-2j * np.pi * trials[:, :, None] * n / ten.RATE).astype("complex64")
        ix = np.arange(len(times))[:, None, None]
        scores = []
        for slot, ref in enumerate(refs):
            ix_time = roi[:, None, None] + ten.TRIM + slot * ten.SLOT + offsets[None, :, None] + n
            v = iq[ix, ix_time]
            prod = v * ref.conj()
            scores.append(
                abs(prod @ np.swapaxes(rot, 1, 2))
                / np.maximum(np.linalg.norm(v, axis=2)[:, :, None] * np.linalg.norm(ref), 1e-20)
            )
        i, j = np.unravel_index(
            (scores[0] + scores[1]).reshape(len(times), -1).argmax(axis=1),
            (len(offsets), len(cfo_grid)),
        )
        r = np.arange(len(times))
        f = trials[r, j]
        quality.extend(np.minimum(scores[0][r, i, j], scores[1][r, i, j]))
        rot_fft = np.exp(-2j * np.pi * f[:, None] * np.arange(64) / ten.RATE)
        spectra = []
        for slot in (1, 2, 3):
            st = roi + offsets[i] + slot * ten.SLOT + 2
            vals = iq[r[:, None], st[:, None] + np.arange(64)]
            spectra.append(fft.fft(vals * rot_fft, axis=1)[:, bins])
        chan = ndimage.gaussian_filter1d(
            spectra[0] / sss[PHYSICAL_BINS % 1024], 1.4, axis=1, mode="nearest"
        )
        for spec, dest in zip(spectra[1:], (output, wrong), strict=True):
            z = spec * chan.conj() / rx
            z /= np.maximum(np.linalg.norm(z, axis=1, keepdims=True), 1e-20)
            dest.extend(z)
    return np.array(output), np.array(wrong), np.array(quality)


@lru_cache(maxsize=1)
def signs_book():
    labels = (np.arange(32768)[:, None] >> np.arange(15)) & 1
    return np.column_stack(
        (np.broadcast_to(MARKER_SIGNS[TRAIN], (32768, len(TRAIN))), 1 - 2 * labels)
    ).astype("float32")


def joint_fit(obs, weights):
    book = signs_book()
    selected = np.r_[TRAIN, np.arange(11, 26)]
    n = len(obs) // 2
    parts = []
    for v, w in zip((obs[:n], obs[n:]), (weights[:n], weights[n:]), strict=True):
        trial = v[:, selected]
        gram = (trial.conj().T @ (w[:, None] * trial)).real.astype("float32")
        likelihood = np.einsum("ij,ij->i", book @ gram, book)
        suffix = int(likelihood.argmax())
        phase = trial @ book[suffix]
        aligned = (v * (phase.conj() / np.maximum(abs(phase), 1e-20))[:, None]).real
        mean = np.average(aligned, axis=0, weights=np.maximum(w, 1e-12))
        parts.append((suffix, int(np.sum(mean[HELD] * MARKER_SIGNS[HELD] > 0))))
    return {
        "early_number": parts[0][0],
        "late_number": parts[1][0],
        "early_held": parts[0][1],
        "late_held": parts[1][1],
        "id_bit_agreement": 15 - (parts[0][0] ^ parts[1][0]).bit_count(),
    }


def fit(z, qualities, shift=0):
    # For a shifted map, retain the physical carrier rotation and refit every phase and ID.
    start = 8 * 24
    pn = nd.pn15()[(21465 + ((start + np.arange(26)) ^ 7)) % 32767]
    tones = nd.DATA[228 + start + shift : 228 + start + shift + 26]
    obs = z[:, np.searchsorted(PHYSICAL_BINS, tones)] * (1 - 2 * pn.astype(int))
    ref = obs[:, TRAIN] @ MARKER_SIGNS[TRAIN]
    corrected = (obs * (ref.conj() / np.maximum(abs(ref), 1e-20))[:, None]).real
    n = len(corrected) // 2
    parts = [corrected[:n], corrected[n:]]
    halves = []
    for p in parts:
        mean = p.mean(axis=0)
        number = int(np.dot((mean[11:26] < 0).astype(int), 1 << np.arange(15)))
        halves.append(
            {
                "epochs": len(p),
                "number": number,
                "held_correct": int(np.sum(mean[HELD] * MARKER_SIGNS[HELD] > 0)),
                "held_marker_means": (mean[HELD] * MARKER_SIGNS[HELD]).tolist(),
                "id_tone_means": mean[11:26].tolist(),
            }
        )
    frozen = np.sign(parts[0].mean(axis=0)[11:26])
    check = (parts[1][:, 11:26] * frozen).mean(axis=1)
    return {
        "all_words_equal_weight": joint_fit(obs, np.ones(len(obs))),
        "all_words_sync_weight": joint_fit(obs, np.maximum(qualities - 0.30, 0) ** 2),
        "early": halves[0],
        "late": halves[1],
        "id_bit_agreement": 15 - (halves[0]["number"] ^ halves[1]["number"]).bit_count(),
        "late_mean_signed_id": float(check.mean()),
        "late_positive_time_eighths": int(
            sum(x.mean() > 0 for x in np.array_split(check, min(8, len(check))))
        ),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("iq", type=Path)
    p.add_argument("seeds", type=Path)
    p.add_argument("sss", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--ut", action="store_true")
    a = p.parse_args()
    seeds = json.loads(a.seeds.read_text())
    if hashlib.sha256(a.sss.read_bytes()).hexdigest() != nd.SSS_SHA:
        p.error("unexpected SSS reference")
    if a.ut:
        raw, sha = ten.render_ut(a.iq, -71, 10_000_000, 8_000_000)
    else:
        raw = np.memmap(a.iq, dtype="<i2", mode="r").reshape(-1, 2)
        log = json.loads((a.iq.parent / "receipt.json").read_text())
        (sha,) = [r["sha256"] for r in log["captures"] if r["file"] == a.iq.name]
    if sha != seeds["sha256"] or len(raw) != seeds["samples"]:
        p.error("seeds belong to another recording")
    sss = io.loadmat(a.sss)["sssVecFull"].ravel()
    t, f, seen, report = timing_track(seeds["sample_cfo_joint"], len(raw))
    z, wrong, q = extract(raw, t, f, sss)
    off, _, _ = extract(raw, t + 3200, f, sss)
    null, _, _ = extract(raw, t, f, sss, phase_null=True)
    report.update(
        iq_sha256=sha,
        seed_file_sha256=hashlib.sha256(a.seeds.read_bytes()).hexdigest(),
        source_epochs=len(t),
        train_anchor_bits=TRAIN.tolist(),
        held_marker_bits=HELD.tolist(),
        groups={},
    )
    for name, keep in (
        ("all", np.ones(len(t), bool)),
        ("sync_above_0p35", q > 0.35),
        ("seeds", seen),
    ):
        if keep.sum() < 8:
            continue
        rows = {
            "correct": fit(z[keep], q[keep]),
            "shift_minus2": fit(z[keep], q[keep], -2),
            "shift_minus1": fit(z[keep], q[keep], -1),
            "shift_plus1": fit(z[keep], q[keep], 1),
            "shift_plus2": fit(z[keep], q[keep], 2),
            "wrong_slot": fit(wrong[keep], q[keep]),
            "wrong_time": fit(off[keep], q[keep]),
            "phase_null": fit(null[keep], q[keep]),
        }
        report["groups"][name] = rows
    a.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
