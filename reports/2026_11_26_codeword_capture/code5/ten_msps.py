"""Search 10, 5 or 2.5 MS/s for directly observed Code 5 number bits on a frame cadence."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

import narrow_directory as nd
import numpy as np
from retune_crc import polarities
from scipy import io, ndimage, signal

RATE = 15_000_000
PERIOD = 20_000
SLOT = 66
TRIM = 3
WIDTH = {10000000: 8000000, 5000000: 4000000, 2500000: 2000000}


def render_ut(path, center, rate, width):
    """Physically decimate to the requested rate before any timing/data search."""
    src, digest = nd.load_samples(path, "ci16", 0, None)
    src *= np.exp(-2j * np.pi * center * nd.SPACING / 250e6 * np.arange(len(src))).astype(
        np.complex64
    )
    down = 250_000_000 // rate
    taps = signal.firwin(48 * down + 1, width / 2, fs=250e6, window=("kaiser", 8.6))
    return signal.resample_poly(src, 1, down, window=taps.astype(np.float32)).astype("<c8"), digest


def cadence_search(iq, refs, span, step, gate):
    """Fold blind PSS/SSS scores at 750 Hz. Retain four separated phase hypotheses."""
    n = len(refs[0])
    power = np.r_[0.0, np.cumsum(abs(iq) ** 2, dtype=np.float64)]
    norm = np.sqrt(np.maximum(power[n:] - power[:-n], 1e-20))
    best = np.zeros(len(norm) - SLOT, dtype=np.float32)
    frequencies = np.zeros(len(best), dtype=np.int32)
    for cfo in range(-span, span + 1, step):
        rot = np.exp(2j * np.pi * cfo * np.arange(n) / RATE)
        corr = []
        for ref in refs:
            z = signal.oaconvolve(iq, (ref * rot).conj()[::-1].astype("complex64"), mode="valid")
            corr.append(abs(z) / (norm * np.linalg.norm(ref)))
        joint = corr[0][:-SLOT] + corr[1][SLOT:]
        larger = joint > best
        best[larger] = joint[larger]
        frequencies[larger] = cfo
    periods = len(best) // PERIOD
    if periods < 3:
        raise ValueError("need at least 3 frame periods per contiguous buffer")
    smooth = ndimage.maximum_filter1d(best, 5)
    floor = float(np.quantile(best, 0.98))
    fold = np.maximum(smooth[: periods * PERIOD].reshape(periods, PERIOD) - floor, 0).sum(axis=0)
    picks = []
    scores = fold.copy()
    for _ in range(4):
        phase = int(np.argmax(scores))
        picks.append((phase, float(scores[phase])))
        scores[(phase + np.arange(-SLOT, SLOT + 1)) % PERIOD] = -1
    hits = []
    for group, (phase, _) in enumerate(picks):
        for left in range(phase, len(best), PERIOD):
            start = max(0, left - 5)
            i = start + int(np.argmax(best[start : min(left + 6, len(best))]))
            if best[i] >= gate and i >= TRIM:
                hits.append((group, i - TRIM, int(frequencies[i]), float(best[i])))
    return hits, picks, floor, float(best.max())


def equalize(iq, start, cfo, sss, center, bw, guard, pn):
    bins = nd.DATA[abs((nd.DATA - center) * nd.SPACING + cfo) <= bw / 2 - guard]
    spectra = []
    for slot in (1, 2):
        t = start + SLOT * slot + 2 + np.arange(64)
        if t[-1] >= len(iq):
            return None
        a = iq[t] * np.exp(-2j * np.pi * cfo * (t - start) / RATE)
        spectra.append(np.fft.fft(a)[(bins - center) % 64])
    corrected = spectra[1] * np.conj(spectra[0]) * sss[bins % 1024] / nd.resource_phase(bins, pn)
    return bins, corrected


def reads(row, pn, shift):
    out = []
    for hard, seen in polarities(row, pn, shift):
        for length in nd.LENGTHS:
            base = 8 * length
            bits = np.flatnonzero(seen[base + 11 : base + 26])
            if len(bits) < 4:
                continue
            anchors = np.flatnonzero(seen[base : base + 11])
            if len(anchors) and not np.array_equal(
                hard[base + anchors], (nd.MARKER >> anchors) & 1
            ):
                continue
            mask = int(np.sum(1 << bits))
            number = int(np.dot(hard[base + 11 + bits].astype(int), 1 << bits))
            out.append((length, mask, number, len(anchors)))
    return out


def analyse(data, sss, args):
    # Interpolate the sampled narrow recording to the OFDM FFT grid.
    iq = nd.convert(
        data, args.rate, args.center_bin * nd.SPACING - args.input_offset, args.bandwidth
    )[::4].copy()
    refs = [r[::4] for r in nd.sync_templates(sss, args.center_bin, args.bandwidth)]
    pn = nd.pn15()
    hits, picks, floor, peak = cadence_search(
        iq, refs, args.cfo_span, args.cfo_step, args.score_gate
    )
    shifts = (0, -8, -2, -1, 1, 2, 8)
    counts = {shift: Counter() for shift in shifts}
    frames = []
    for group, start, cfo, sync in hits:
        # Refine CFO on a fixed epoch by fitting both narrowband sync references.
        left = start + TRIM
        parts = [
            iq[left + j * SLOT : left + j * SLOT + len(ref)]
            * ref.conj()
            / max(
                np.linalg.norm(ref)
                * np.linalg.norm(iq[left + j * SLOT : left + j * SLOT + len(ref)]),
                1e-20,
            )
            for j, ref in enumerate(refs)
        ]
        trials = cfo + np.arange(-4, 5) * args.cfo_step / 5
        rot = np.exp(-2j * np.pi * trials[:, None] * np.arange(len(refs[0])) / RATE)
        cfo = float(trials[np.argmax(sum(abs(rot @ p) for p in parts))])
        row = equalize(iq, start, cfo, sss, args.center_bin, args.bandwidth, args.guard, pn)
        if row is None:
            continue
        for shift in shifts:
            candidates = reads(row, pn, shift)
            for length, mask, value, _ in set(candidates):
                counts[shift][group, length, mask, value] += 1
            if shift == 0 and candidates:
                frames.append(
                    {
                        "group": group,
                        "start_15m": start,
                        "cfo": cfo,
                        "sync": sync,
                        "hypotheses": [
                            {
                                "length": length,
                                "mask": mask,
                                "value": value,
                                "direct_marker_bits": n,
                            }
                            for length, mask, value, n in candidates
                        ],
                    }
                )
    summary = {
        str(s): [
            {"group": g, "length": length, "mask": m, "value": v, "count": c}
            for (g, length, m, v), c in t.most_common(12)
        ]
        for s, t in counts.items()
    }
    return {
        "blind_fold_phases_scores": picks,
        "scan_peak": peak,
        "98pct_score_floor": floor,
        "sync_proposals": len(hits),
        "frames": frames,
        "top_counts_by_shift": summary,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("iq", type=Path)
    p.add_argument("sss", type=Path)
    p.add_argument("--render-ut", action="store_true")
    p.add_argument("--format", choices=nd.FORMATS, default="ci16")
    p.add_argument("--rate", type=int, choices=WIDTH, default=10_000_000)
    p.add_argument(
        "--input-offset", type=float, required=True, help="input center minus channel bin zero (Hz)"
    )
    p.add_argument("--center-bin", type=int, required=True)
    p.add_argument("--cfo-span", type=int, default=400_000)
    p.add_argument("--cfo-step", type=int, default=100_000)
    p.add_argument("--score-gate", type=float, default=1.15)
    p.add_argument("--guard", type=float, default=100_000)
    p.add_argument("--bandwidth", type=int)
    p.add_argument("--conjugate", action="store_true")
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    if hashlib.sha256(a.sss.read_bytes()).hexdigest() != nd.SSS_SHA:
        p.error("unexpected SSS reference")
    a.bandwidth = a.bandwidth or WIDTH[a.rate]
    if a.render_ut:
        if a.input_offset != a.center_bin * nd.SPACING:
            p.error("rendered UT IQ centered at selected bin")
        iq, digest = render_ut(a.iq, a.center_bin, a.rate, a.bandwidth)
    else:
        iq, digest = nd.load_samples(a.iq, a.format, 0, None)
    iq_digest = hashlib.sha256(np.ascontiguousarray(iq, dtype="<c8").tobytes()).hexdigest()
    if a.conjugate:
        iq = iq.conj()
    report = analyse(iq, io.loadmat(a.sss)["sssVecFull"].ravel(), a)
    report.update(
        source_sha256=digest,
        narrow_cf32_sha256=iq_digest,
        samples=len(iq),
        parameters={k: v for k, v in vars(a).items() if k not in ("iq", "sss", "output")},
    )
    a.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
