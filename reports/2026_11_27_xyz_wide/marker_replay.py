"""Recover Code 5 record markers and held-out coordinates from wide IQ."""

import argparse
import hashlib
import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from scipy import signal

from leo.analysis.starlink.interior_waveform import (
    RATE,
    SLOT,
    SPACING,
    TRIM,
    convert,
    resource_phase,
    sync_templates,
)
from leo.analysis.starlink.position_probe import axis_model
from leo.analysis.starlink.position_sync import search_folded_sync
from leo.scanner.position_scan import position_targets

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "2026_11_26_codeword_capture" / "code5"))
from narrow_directory import DATA, LENGTHS, MARKER  # noqa: E402

SYNC_RATE = 10_000_000
SYNC_BW = 8_000_000
GUARD = 400_000
FFT = RATE // SPACING
CP = SLOT - FFT
TRAIN = np.arange(11)
HOLD = np.arange(44, 56)
AXES = np.arange(60, 252).reshape(3, 64)
KNOWN = np.array([(MARKER >> int(bit)) & 1 for bit in range(56)], dtype=np.uint8)


def downconvert(values, rate, shift, bandwidth=SYNC_BW):
    common = math.gcd(rate, SYNC_RATE)
    up, down = SYNC_RATE // common, rate // common
    taps = signal.firwin(48 * max(up, down) + 1, bandwidth / 2, fs=rate * up)
    mixer = np.exp(-2j * np.pi * shift / rate * np.arange(values.shape[-1])).astype(np.complex64)
    return signal.resample_poly(values * mixer, up, down, axis=-1, window=taps.astype("float32"))


def find_clock(raw, rate, offset, bandwidth, sss):
    step = min(60, int((bandwidth / 2 - 5_000_000) / SPACING))
    if step < 1:
        raise ValueError("wide replay needs more than 10 MHz of available spectrum")
    middle = round(offset / SPACING)
    fits = []
    for center in (middle - step, middle, middle + step):
        narrow = downconvert(raw, rate, center * SPACING - offset)
        fit = search_folded_sync(
            narrow, sync_templates(sss, center, SYNC_BW), fold_entire_visit=True
        )
        if fit is not None:
            fits.append((center, fit))
    passing = [(c, fit) for c, fit in fits if fit.qualified]
    best = max(passing, key=lambda v: v[1].score)[1] if passing else None
    diagnostics = [
        dict(center_bin=c, score=f.score, qualified=f.qualified, cfo_hz=f.cfo_hz) for c, f in fits
    ]
    return best, diagnostics


def refine_slot(wide, refs, predicted, cfo):
    nref = len(refs[0])
    cuts = predicted + TRIM + np.arange(-15, 16)
    if cuts[0] < 0 or cuts[-1] + SLOT + nref > wide.shape[-1]:
        return None
    indices = cuts[:, None] + np.arange(nref)[None, :]
    frequencies = np.arange(-80_000, 80_001, 10_000) + cfo
    rotation = np.exp(-2j * np.pi * np.arange(nref)[:, None] * frequencies / RATE)
    scores = []
    for i, ref in enumerate(refs):
        samples = wide[:, indices + i * SLOT]
        samples /= np.maximum(np.linalg.norm(samples, axis=-1, keepdims=True), 1e-12)
        bank = (rotation * (ref.conj() / np.linalg.norm(ref))[:, None]).astype(np.complex64)
        scores.append(abs(samples @ bank))
    coherent = scores[0] + scores[1]
    rx, time_cell, freq_cell = np.unravel_index(coherent.argmax(), coherent.shape)
    return (
        int(rx),
        int(cuts[time_cell] - TRIM),
        int(frequencies[freq_cell]),
        tuple(float(s[rx, time_cell, freq_cell]) for s in scores),
    )


def payload(wide, first, carrier, center, sss, sequence, symbol):
    spectra = []
    for symbol_index in (1, symbol):
        time = first + symbol_index * SLOT + CP + np.arange(FFT)
        if time[-1] >= len(wide):
            return None
        corrected = wide[time] * np.exp(-2j * np.pi * carrier * (time - first) / RATE)
        spectra.append(np.fft.fft(corrected)[(DATA - center) % FFT])
    return spectra[1] * spectra[0].conj() * sss[DATA % 1024] / resource_phase(DATA, sequence)


def test_marker(observations, available, sequence, layout, resource_shift=0):
    # Fit the sign and complex phase exclusively from the documented training
    # bits. The held marker, ID and coordinate bits never select phase.
    start = layout * 8
    data_start = 228 + start + resource_shift
    mode = "full_marker"
    train, hold = TRAIN, HOLD
    if not available[data_start + TRAIN].all():
        mode = "late_marker_only"
        train, hold = HOLD[:5], HOLD[5:]
    if not available[data_start + np.r_[train, hold]].all():
        return None
    indices = np.arange(252)
    scramble = sequence[(21465 + ((indices + start) ^ 7)) % 32767]
    values = observations[data_start + indices]
    unit = values / np.maximum(abs(values), 1e-20)
    revealed = unit * (1 - 2 * scramble.astype(int))
    anchor = np.mean(revealed[train] * (1 - 2 * KNOWN[train].astype(int)))
    corrected = (revealed * np.exp(-1j * np.angle(anchor))).real
    decided = corrected < 0
    errors = int(np.sum(decided[hold] != KNOWN[hold]))
    result = dict(
        layout=layout,
        marker=mode,
        training_coherence=float(abs(anchor)),
        held_errors=errors,
    )
    independent = available[data_start + indices[11:44]]
    hold_products = corrected[hold] * (1 - 2 * KNOWN[hold].astype(int))
    result["holdout_mean_projection"] = float(np.mean(hold_products))
    result["held_bit_signed_projection"] = hold_products.tolist()
    result["independent_bpsk_carriers"] = int(independent.sum())
    result["after_training_bpsk_concentration"] = (
        float(abs(np.mean(unit[11:44][independent] ** 2))) if independent.any() else 0.0
    )
    if (
        errors
        or abs(anchor) < 0.75
        or result["independent_bpsk_carriers"] < 12
        or result["holdout_mean_projection"] < 0.65
        or result["after_training_bpsk_concentration"] < 0.55
    ):
        return result
    identity = indices[11:26]
    retained = np.flatnonzero(available[data_start + identity]).tolist()
    result["id_mask"] = sum(1 << i for i in retained)
    result["id_value"] = sum(int(decided[identity[i]]) << i for i in retained)
    if result["id_mask"] == 0x7FFF:
        result["id_low15"] = result["id_value"]
    measured = {}
    for axis, field in zip("XYZ", AXES, strict=True):
        keep = available[data_start + field]
        mask = sum(1 << bit for bit in np.flatnonzero(keep).tolist())
        number = sum(int(decided[field[bit]]) << bit for bit in np.flatnonzero(keep).tolist())
        measured[axis] = dict(mask=f"{mask:016x}", word=f"{number:016x}")
    result["measured"] = measured
    return result


def replay(raw, rate, offset, bandwidth):
    sss, sequence = axis_model("X")[1::2]
    fit, folds = find_clock(raw, rate, offset, bandwidth, sss)
    report = dict(folds=folds, frames=[], profile_center_bin=offset / SPACING)
    if fit is None:
        return report
    center = round(offset / SPACING)
    # Integer FFT center costs at most half a bin of symmetric width.
    width = bandwidth - 2 * abs(center * SPACING - offset)
    wide = np.stack([convert(lane, rate, center * SPACING - offset, width) for lane in raw])
    refs = sync_templates(sss, center, width)
    report["fold_cfo_hz"] = fit.cfo_hz
    for expected in fit.slot_samples:
        pred = round(expected * RATE / SYNC_RATE) - TRIM
        proof = refine_slot(wide, refs, pred, fit.cfo_hz)
        if proof is None:
            continue
        rx, first, cfo, strengths = proof
        if sum(strengths) < 0.55 or min(strengths) < 0.18:
            continue
        available = abs((DATA - center) * SPACING + cfo) <= width / 2 - GUARD
        outputs = {}
        for name, data_symbol, shift in (
            ("record", 2, 0),
            ("previous_resource", 2, -1),
            ("next_resource", 2, 1),
            ("next_symbol", 3, 0),
        ):
            values = payload(wide[rx], first, cfo, center, sss, sequence, data_symbol)
            if values is None:
                continue
            outputs[name] = [
                result
                for layout in LENGTHS
                if (result := test_marker(values, available, sequence, layout, shift)) is not None
            ]
        report["frames"].append(
            dict(time_s=first / RATE, rx=rx, cfo_hz=cfo, sync=strengths, **outputs)
        )
    return report


def evaluate_capture(job):
    path, row, rate, width = job
    geometry = {
        t.channel: t.if_center_hz - 26.5 * SPACING
        for t in position_targets()
        if t.target_id.endswith("-X")
    }
    offset = row["observed_if_hz"] - geometry[row["channel"]]
    src = path / row["path"]
    with src.open("rb") as stream:
        identity = hashlib.file_digest(stream, "sha256").hexdigest()
    if identity != row["sha256"]:
        raise ValueError(f"IQ digest mismatch for {src}")
    receivers = row.get("receivers", 2)
    if receivers not in (1, 2) or src.stat().st_size != row["samples"] * receivers * 4:
        raise ValueError(f"IQ size mismatch for {src}")
    interleaved = np.memmap(src, mode="r", dtype="<i2").reshape(-1, receivers, 2)
    lanes = (interleaved[:, :, 0].astype("float32") + 1j * interleaved[:, :, 1]).T
    return {**row, **replay(lanes, rate, offset, width)}


def evaluate_public(path, rate=30_720_000, bandwidth=28_000_000, k=-14.5):
    original = np.memmap(path, mode="r", dtype="<i2").reshape(-1, 2)
    combined = (original[:, 0].astype("float32") + 1j * original[:, 1]).astype("complex64")
    source_rate = 250_000_000
    offset = k * SPACING
    mixed = combined * np.exp(-2j * np.pi * offset / source_rate * np.arange(len(original)))
    common = math.gcd(source_rate, rate)
    up, down = rate // common, source_rate // common
    coeff = signal.firwin(24 * max(up, down) + 1, bandwidth / 2, fs=source_rate * up).astype(
        "float32"
    )
    projected = signal.resample_poly(mixed.astype("complex64"), up, down, window=coeff)
    return replay(projected[None], rate, offset, bandwidth)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=Path)
    mode.add_argument("--public", type=Path)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.public:
        result = evaluate_public(args.public)
    else:
        lines = (args.capture / "capture.jsonl").read_text().splitlines()
        records = [json.loads(line) for line in lines]
        setup = next(row["settings"] for row in records if row["event"] == "configured")
        rate, width = int(setup["sample_rate_hz"]), int(setup["bandwidth_hz"])
        jobs = [
            (args.capture, row, rate, width)
            for row in records
            if row.get("event") == "capture" and row.get("profile") == "id-x"
        ]
        with ProcessPoolExecutor(args.workers) as pool:
            result = list(pool.map(evaluate_capture, jobs))
    args.output.write_text(json.dumps(result, allow_nan=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
