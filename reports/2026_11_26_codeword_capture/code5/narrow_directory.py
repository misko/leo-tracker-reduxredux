"""Blind narrowband PSS/SSS acquisition and CRC24 directory check for the r=228 layout."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy import io, signal

from leo.analysis.starlink.interior_waveform import (
    convert,
    pn15,
    refine,
    resource_phase,
    sync_templates,
)

SPACING = 234_375
RATE = 60_000_000
SLOT = 264
FFT = 256
CP = 8
TRIM = 12
DATA = np.array(
    [
        k
        for k in range(-512, 512)
        if k not in (-2, -1, 0, 1) and not (-496 <= k <= -489 or 488 <= k <= 495)
    ]
)
REVERSE = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))
SSS_SHA = "d1e35826279baf0fc3e5a6fa3d34e5a83dd525956132ad9cecdb2af48450f982"
LENGTHS = (20, 24, 32, 36, 40, 48, 52, 60)
FORMATS = ("ci16", "cf32", "dma-rx0", "dma-rx1")
PREFIX_BITS = 56
# E078 and E096 agree on these outer bits in both independent captures.
# Withhold all 33 candidate number bits (E096 cannot distinguish widths 15..33).
MARKER = int.from_bytes(bytes.fromhex("00460000003070"), "little")
MARKER_MASK = ((1 << 11) - 1) | (((1 << 12) - 1) << 44)


def crc_syndrome(data):
    value = int.from_bytes(data.translate(REVERSE), "big") ^ (0xF4CAD4 << (8 * len(data)))
    while value.bit_length() >= 25:
        value ^= 0x11F21C5 << (value.bit_length() - 25)
    return value ^ 0x530AC1


def directory_crc(data):
    return crc_syndrome(data) == 0


def acquire(iq, templates, span, step, score_gate):
    n = SLOT - 2 * TRIM
    energy = np.r_[0.0, np.cumsum(abs(iq) ** 2, dtype=np.float64)]
    energy = np.sqrt(np.maximum(1e-24, energy[n:] - energy[:-n]))
    possible = []
    times = np.arange(n) / RATE
    for cfo in range(-span, span + 1, step):
        rotation = np.exp(2j * np.pi * cfo * times)
        measurements = []
        for ref in templates:
            kernel = (ref * rotation)[::-1].conj().astype("complex64")
            val = signal.oaconvolve(iq, kernel, mode="valid")
            measurements.append(abs(val) / (energy * np.linalg.norm(ref)))
        joint = measurements[0][:-SLOT] + measurements[1][SLOT:]
        indices = signal.find_peaks(joint, height=score_gate, distance=SLOT * 2)[0]
        possible.extend((float(joint[i]), int(i - TRIM), cfo) for i in indices if i >= TRIM)
    possible.sort(reverse=True)
    frames = []
    for score, start, cfo in possible:
        if all(abs(start - prev[1]) > SLOT for prev in frames):
            frames.append((score, start, cfo))
    return sorted(frames, key=lambda row: row[1])


def decode_equalized(values, bins, pn, resource_shift=0):
    # Fit common BPSK phase using all usable data resources. Resolve its sign by the directory CRC.
    unit = values / np.maximum(abs(values), 1e-20)
    axis = np.mean(unit**2)
    projected = (values * np.exp(-0.5j * np.angle(axis))).real
    index = {int(k): i for i, k in enumerate(bins)}
    system = DATA[228 + resource_shift :]
    mask = np.isin(system, bins)
    scramble = pn[(21465 + (np.arange(len(system)) ^ 7)) % 32767]
    if not mask[:8].all():
        return float(abs(axis)), []
    candidates = []
    for negative in [False, True]:
        hard = np.zeros(len(system), np.uint8)
        for bit in np.flatnonzero(mask):
            hard[bit] = int((projected[index[int(system[bit])]] < 0) != negative) ^ scramble[bit]
        packed = np.packbits(hard, bitorder="little").tobytes()
        length = packed[0]
        if not 4 <= length <= len(hard) // 8 or not mask[: length * 8].all():
            continue
        if not directory_crc(packed[:length]):
            continue
        start = length * 8 + 11
        suffix = None
        if start + 15 <= len(mask) and mask[start : start + 15].all():
            suffix = int(np.dot(hard[start : start + 15].astype(int), 1 << np.arange(15)))
        candidates.append(
            {
                "length_bytes": length,
                "directory_hex": packed[:length].hex(),
                "spacecraft_number_low15": suffix,
                "inverted": negative,
            }
        )
    return float(abs(axis)), candidates


def partial_observations(values, bins, pn, resource_shift=0):
    """Read the empirical record marker or directory header from one window."""
    unit = values / np.maximum(abs(values), 1e-20)
    axis = np.mean(unit**2)
    if abs(axis) < 0.6:
        return [], []
    signs = (values * np.exp(-0.5j * np.angle(axis))).real < 0
    grid = DATA[228 + resource_shift :]
    local_index = {int(k): i for i, k in enumerate(bins)}
    scramble = pn[(21465 + (np.arange(len(grid)) ^ 7)) % 32767]
    marker_hits, header_hits = [], []
    for length in (0, *LENGTHS):
        start = length * 8
        lookup = [local_index.get(int(k)) for k in grid[start : start + PREFIX_BITS]]
        if None in lookup:
            continue
        bits = signs[lookup] ^ scramble[start : start + PREFIX_BITS]
        for inverted in (False, True):
            prefix = np.packbits(bits ^ inverted, bitorder="little").tobytes()
            word = int.from_bytes(prefix, "little")
            if length == 0:
                if prefix[0] in LENGTHS and prefix[1:5] == bytes.fromhex("0001f00f"):
                    header_hits.append(
                        {
                            "observed_length_bytes": prefix[0],
                            "first_seven_bytes_hex": prefix.hex(),
                            "first_entry_span": int.from_bytes(prefix[5:7], "little") >> 4,
                        }
                    )
            elif (word ^ MARKER) & MARKER_MASK == 0:
                marker_hits.append(
                    {
                        "layout_length_hypothesis_bytes": length,
                        "record_prefix_hex": prefix.hex(),
                        "spacecraft_number_low15": (word >> 11) & 0x7FFF,
                        "following_field_bits_26_through_43": (word >> 26) & ((1 << 18) - 1),
                        "direct_id_bits": 15,
                    }
                )
    return marker_hits, header_hits


def equalized_bins(iq, start, cfo, sss, center_bin, bandwidth, guard, pn):
    local_bins = DATA[abs((DATA - center_bin) * SPACING + cfo) <= bandwidth / 2 - guard]
    if not len(local_bins):
        raise ValueError("no carriers inside the usable passband")
    sub = []
    for slot in (1, 2):
        t = start + slot * SLOT + CP + np.arange(FFT)
        if t[-1] >= len(iq):
            return None
        v = iq[t] * np.exp(-2j * np.pi * cfo * (t - start) / RATE)
        sub.append(np.fft.fft(v)[(local_bins - center_bin) % FFT])
    ref = sss[local_bins % 1024]
    observed = sub[1] * np.conj(sub[0]) * ref / resource_phase(local_bins, pn)
    return local_bins, observed


def read_frame(iq, start, cfo, sss, center_bin, bandwidth, guard, pn):
    data = equalized_bins(iq, start, cfo, sss, center_bin, bandwidth, guard, pn)
    if data is None:
        return None
    local_bins, observed = data
    axis, hypotheses = decode_equalized(observed, local_bins, pn)
    _, wrong_resource = decode_equalized(observed, local_bins, pn, resource_shift=1)
    records, headers = partial_observations(observed, local_bins, pn)
    shifted_records, shifted_headers = partial_observations(
        observed, local_bins, pn, resource_shift=1
    )
    return {
        "bpsk_axis_concentration": axis,
        "directory_candidates": hypotheses,
        "shifted_one_resource_candidates": wrong_resource,
        "empirical_marker_candidates": records,
        "directory_header_candidates": headers,
        "shifted_empirical_marker_candidates": shifted_records,
        "shifted_directory_header_candidates": shifted_headers,
    }


def load_samples(path, fmt, start, samples):
    if start < 0 or (samples is not None and samples < 1):
        raise ValueError("invalid sample range")
    if fmt == "cf32":
        raw = np.memmap(path, "<c8", mode="r")
    else:
        raw = np.memmap(path, "<i2", mode="r").reshape(-1, 2 if fmt == "ci16" else 4)
    raw = raw[start : None if samples is None else start + samples]
    if not len(raw) or (samples is not None and samples != len(raw)):
        raise ValueError("requested sample range exceeds the input")
    digest = hashlib.sha256(memoryview(raw).cast("B")).hexdigest()
    if fmt == "cf32":
        return raw, digest
    channel = 2 if fmt == "dma-rx1" else 0
    return raw[:, channel].astype("float32") + 1j * raw[:, channel + 1].astype("float32"), digest


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("iq", type=Path, help="little-endian interleaved CI16 samples")
    p.add_argument("sss", type=Path, help="Qin supplementary sssVec.mat")
    p.add_argument("--sample-rate", type=int, required=True)
    p.add_argument("--input-center-minus-bin-zero", type=float, required=True, help="Hz")
    p.add_argument("--center-bin", type=int, default=-167)
    p.add_argument("--bandwidth", type=int, default=56_000_000)
    p.add_argument("--guard", type=float, default=1e6)
    p.add_argument("--cfo-span", type=int, default=300_000)
    p.add_argument("--cfo-step", type=int, default=100_000)
    p.add_argument("--score-gate", type=float, default=0.9)
    p.add_argument("--format", choices=FORMATS, default="ci16")
    p.add_argument(
        "--conjugate", action="store_true", help="conjugate spectrally inverted input before mixing"
    )
    p.add_argument("--start-sample", type=int, default=0)
    p.add_argument("--samples", type=int, help="process this many contiguous input samples")
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    if hashlib.sha256(args.sss.read_bytes()).hexdigest() != SSS_SHA:
        raise ValueError("unexpected SSS reference")
    sss = io.loadmat(args.sss)["sssVecFull"].ravel()
    raw, digest = load_samples(args.iq, args.format, args.start_sample, args.samples)
    if args.conjugate:
        raw = raw.conj()
    iq = convert(
        raw,
        args.sample_rate,
        args.center_bin * SPACING - args.input_center_minus_bin_zero,
        args.bandwidth,
    )
    refs = sync_templates(sss, args.center_bin, args.bandwidth)
    pn = pn15()
    result = {
        "source_slice_sha256": digest,
        "frame_time_origin": "first selected input sample",
        "sss_sha256": SSS_SHA,
        "source_samples": len(raw),
        "output_samples": len(iq),
        "parameters": {k: v for k, v in vars(args).items() if k not in ("iq", "sss", "output")},
        "processing_rate_hz": RATE,
        "frames": [],
    }
    for _, start, cfo in acquire(iq, refs, args.cfo_span, args.cfo_step, args.score_gate):
        _, start, cfo, marks = refine(iq, refs, start, cfo, args.cfo_step)
        frame = read_frame(iq, start, cfo, sss, args.center_bin, args.bandwidth, args.guard, pn)
        if frame is not None:
            result["frames"].append(
                {
                    "start_sample_60m": start,
                    "time_from_first_sample_s": start / RATE,
                    "cfo_hz": cfo,
                    "pss_sss_correlations": marks,
                    **frame,
                }
            )
    rendered = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered)
    else:
        print(rendered, end="")


if __name__ == "__main__":
    main()
