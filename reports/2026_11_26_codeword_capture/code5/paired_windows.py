"""Same-frame direct ID and partially observed CRC24 from two disjoint narrow bands."""

import argparse
import hashlib
import json
from itertools import product
from pathlib import Path

import narrow_directory as nd
import numpy as np
from scipy import io


def solve_directory(bits, visible):
    """Fill uniquely solvable missing bits and report independent check bits remaining."""
    erased = np.flatnonzero(~visible)
    # At least eight unspent syndrome checks must remain, in addition to the held-out RF controls.
    if len(erased) > 16:
        return None
    raw = bytearray(np.packbits(bits, bitorder="little").tobytes())
    syndrome = nd.crc_syndrome(raw)
    basis = {}
    for index, bit in enumerate(erased):
        raw[bit // 8] ^= 1 << (bit % 8)
        residual = nd.crc_syndrome(raw) ^ syndrome
        raw[bit // 8] ^= 1 << (bit % 8)
        combination = 1 << index
        while residual and residual.bit_length() in basis:
            other, mask = basis[residual.bit_length()]
            residual ^= other
            combination ^= mask
        if not residual:
            return None
        basis[residual.bit_length()] = (residual, combination)
    solution = 0
    while syndrome:
        pair = basis.get(syndrome.bit_length())
        if pair is None:
            return None
        syndrome ^= pair[0]
        solution ^= pair[1]
    for index, bit in enumerate(erased):
        raw[bit // 8] ^= ((solution >> index) & 1) << (bit % 8)
    assert nd.directory_crc(raw)
    return bytes(raw), 24 - len(basis)


def paired_candidates(arms, pn, shift=0):
    grid = nd.DATA[228 + shift :]
    indices = {int(k): i for i, k in enumerate(grid)}
    scramble = pn[(21465 + (np.arange(len(grid)) ^ 7)) % 32767]
    out = []
    for polarities in product([False, True], repeat=len(arms)):
        hard = np.zeros(len(grid), dtype=np.uint8)
        seen = np.zeros(len(grid), dtype=bool)
        overlap_disagrees = False
        for (bins, values), invert in zip(arms, polarities, strict=True):
            unit = values / np.maximum(abs(values), 1e-20)
            axis = np.mean(unit**2)
            if abs(axis) < 0.6:
                break
            signs = (values * np.exp(-0.5j * np.angle(axis))).real < 0
            for k, sign in zip(bins, signs, strict=True):
                i = indices.get(int(k))
                if i is None:
                    continue
                value = sign ^ invert ^ bool(scramble[i])
                if seen[i] and hard[i] != value:
                    overlap_disagrees = True
                hard[i] = value
                seen[i] = True
        else:
            if overlap_disagrees or not seen[:8].all():
                continue
            length = int(np.dot(hard[:8].astype(int), 1 << np.arange(8)))
            stop = 8 * length
            if length < 4 or stop + 26 > len(grid) or not seen[stop + 11 : stop + 26].all():
                continue
            decoded = solve_directory(hard[:stop], seen[:stop])
            if decoded is None:
                continue
            blob, checks = decoded
            suffix = int(np.dot(hard[stop + 11 : stop + 26].astype(int), 1 << np.arange(15)))
            out.append(
                {
                    "directory_length": length,
                    "directory_hex": blob.hex(),
                    "erased_directory_bits": np.flatnonzero(~seen[:stop]).tolist(),
                    "independent_crc_check_bits": checks,
                    "spacecraft_number_low15": suffix,
                    "direct_id_bits": 15,
                }
            )
    return out


def acquire_arm(path, input_rate, input_offset, sss, pn, center_bin, bw, guard, span, step, gate):
    raw, _ = nd.load_samples(path, "ci16", 0, None)
    return arm_rows(raw, input_rate, input_offset, sss, pn, center_bin, bw, guard, span, step, gate)


def arm_rows(values, input_rate, input_offset, sss, pn, center_bin, bw, guard, span, step, gate):
    iq = nd.convert(values, input_rate, center_bin * nd.SPACING - input_offset, bw)
    refs = nd.sync_templates(sss, center_bin, bw)
    result = []
    for _, start, cfo in nd.acquire(iq, refs, span, step, gate):
        _, start, cfo, mark = nd.refine(iq, refs, start, cfo, step)
        row = nd.equalized_bins(iq, start, cfo, sss, center_bin, bw, guard, pn)
        if row is not None:
            result.append((start, cfo, mark, row))
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "iq",
        type=Path,
        nargs=2,
        help="simultaneous CI16, or the same wideband file twice for replay",
    )
    p.add_argument("--sss", type=Path, required=True)
    p.add_argument("--sample-rates", nargs=2, type=int, required=True)
    p.add_argument("--input-center-minus-bin-zero", nargs=2, type=float, required=True)
    p.add_argument("--center-bins", nargs=2, type=int, default=[-227, -108])
    p.add_argument("--bandwidth", type=int, default=25_000_000)
    p.add_argument("--guard", type=float, default=400_000)
    p.add_argument("--cfo-span", type=int, default=300_000)
    p.add_argument("--cfo-step", type=int, default=100_000)
    p.add_argument("--score-gate", type=float, default=0.9)
    p.add_argument(
        "--second-minus-first-start-us",
        type=float,
        default=0,
        help="measured difference of first-sample timestamps between input files",
    )
    p.add_argument("--pair-tolerance-us", type=float, default=0.6)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    if hashlib.sha256(a.sss.read_bytes()).hexdigest() != nd.SSS_SHA:
        raise ValueError("unexpected SSS reference")
    sss = io.loadmat(a.sss)["sssVecFull"].ravel()
    pn = nd.pn15()
    first, second = [
        acquire_arm(
            path,
            rate,
            offset,
            sss,
            pn,
            center,
            a.bandwidth,
            a.guard,
            a.cfo_span,
            a.cfo_step,
            a.score_gate,
        )
        for path, rate, offset, center in zip(
            a.iq, a.sample_rates, a.input_center_minus_bin_zero, a.center_bins, strict=True
        )
    ]
    pairs = []
    for start, cfo, marks, row in first:
        hits = [
            v
            for v in second
            if abs((v[0] - start) / nd.RATE * 1e6 + a.second_minus_first_start_us)
            <= a.pair_tolerance_us
        ]
        if len(hits) != 1:
            continue
        other, f, other_marks, other_row = hits[0]
        rows = (row, other_row)
        pairs.append(
            {
                "start_samples_60m": [start, other],
                "cfo_hz": [cfo, f],
                "sync_scores": [marks, other_marks],
                "candidates": paired_candidates(rows, pn),
                "shifted_one_resource_candidates": paired_candidates(rows, pn, shift=1),
            }
        )
    output = {
        "iq_sha256": [hashlib.sha256(path.read_bytes()).hexdigest() for path in a.iq],
        "parameters": {k: v for k, v in vars(a).items() if k not in ("iq", "sss", "output")},
        "acquired_frames_per_band": [len(first), len(second)],
        "pairs": pairs,
    }
    a.output.write_text(json.dumps(output, indent=2) + "\n")


if __name__ == "__main__":
    main()
