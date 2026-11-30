"""Cross-check frozen directory prefix hypotheses against later IQ at the directory CRC and ID."""

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import narrow_directory as nd
import numpy as np
from paired_windows import arm_rows, solve_directory
from scipy import io


def polarities(row, pn, shift=0):
    bins, values = row
    unit = values / np.maximum(abs(values), 1e-20)
    axis = np.mean(unit**2)
    if abs(axis) < 0.6:
        return
    grid = nd.DATA[228 + shift :]
    seen = np.isin(grid, bins)
    (indices,) = np.nonzero(seen)
    signs = (values * np.exp(-0.5j * np.angle(axis))).real < 0
    observed = signs[np.searchsorted(bins, grid[indices])]
    scramble = pn[(21465 + (indices ^ 7)) % 32767]
    for invert in (False, True):
        bits = np.zeros(len(grid), dtype=np.uint8)
        bits[seen] = observed ^ scramble ^ invert
        yield bits, seen


def prefix_bank(frames, pn):
    bank = defaultdict(list)
    for start, _, _, row in frames:
        for bits, seen in polarities(row, pn):
            if not seen[:56].all():
                continue
            header = np.packbits(bits[:56], bitorder="little").tobytes()
            length = header[0]
            if length not in nd.LENGTHS or header[1:5] != bytes.fromhex("0001f00f"):
                continue
            # Retain only contiguous observations; withhold all source CRC bits.
            before_crc = (length - 3) * 8
            holes = np.flatnonzero(~seen[:before_crc])
            count = before_crc if not len(holes) else int(holes[0])
            packed = np.packbits(bits[:count], bitorder="little").tobytes()
            bank[length, count, packed].append(start)
    return bank


def transferred_candidates(row, bank, pn, shift=0, flip_prefix=False):
    candidates = []
    for bits, seen in polarities(row, pn, shift):
        for (length, count, packed), starts in bank.items():
            stop = 8 * length
            if not seen[stop - 24 : stop].all() or not seen[stop + 11 : stop + 26].all():
                continue
            known = np.unpackbits(np.frombuffer(packed, dtype=np.uint8), bitorder="little")[:count]
            if flip_prefix:
                known = known.copy()
                known[8] ^= 1  # Unobserved in the directory-tail window.
            overlap = seen[:count]
            if (bits[:count][overlap] != known[overlap]).any():
                continue
            hard = bits[:stop].copy()
            union = seen[:stop].copy()
            hard[:count] = known
            union[:count] = True
            decoded = solve_directory(hard, union)
            if decoded is None:
                continue
            directory, checks = decoded
            suffix = int(np.dot(bits[stop + 11 : stop + 26].astype(int), 1 << np.arange(15)))
            candidates.append(
                {
                    "directory_length_hypothesis_bytes": length,
                    "candidate_directory_hex": directory.hex(),
                    "transferred_only_bits": int((~overlap).sum()),
                    "overlap_bits": int(overlap.sum()),
                    "fitted_directory_bits": np.flatnonzero(~union).tolist(),
                    "direct_target_directory_bits": int(seen[:stop].sum()),
                    "direct_target_crc_bits": 24,
                    "remaining_crc_checks": checks,
                    "bank_support": len(starts),
                    "source_prefix_hex": packed.hex(),
                    "spacecraft_number_low15": suffix,
                    "direct_target_id_bits": 15,
                }
            )
    return candidates


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("iq", type=Path, nargs=2, help="prefix then tail/ID IQ, at separate epochs")
    p.add_argument("--sss", type=Path, required=True)
    p.add_argument("--sample-rates", nargs=2, type=int, required=True)
    p.add_argument("--input-center-minus-bin-zero", nargs=2, type=float, required=True)
    p.add_argument("--center-bins", nargs=2, type=int, default=[-220, -110])
    p.add_argument("--start-samples", nargs=2, type=int, default=[0, 0])
    p.add_argument(
        "--samples", nargs=2, type=int, required=True, help="contiguous input counts per file"
    )
    p.add_argument("--format", choices=nd.FORMATS, default="ci16")
    p.add_argument("--conjugate", action="store_true")
    p.add_argument("--bandwidth", type=int, default=28_000_000)
    p.add_argument("--guard", type=float, default=400_000)
    p.add_argument("--cfo-span", type=int, default=300_000)
    p.add_argument("--cfo-step", type=int, default=100_000)
    p.add_argument("--score-gate", type=float, default=0.9)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    if args.iq[0].samefile(args.iq[1]):
        left, right = args.start_samples
        if max(left, right) < min(left + args.samples[0], right + args.samples[1]):
            p.error("use disjoint epochs for a single source file")
    if hashlib.sha256(args.sss.read_bytes()).hexdigest() != nd.SSS_SHA:
        raise ValueError("unexpected SSS reference")
    sss = io.loadmat(args.sss)["sssVecFull"].ravel()
    rows, hashes = [], []
    pn = nd.pn15()
    for k, path in enumerate(args.iq):
        data, digest = nd.load_samples(path, args.format, args.start_samples[k], args.samples[k])
        hashes.append(digest)
        if args.conjugate:
            data = data.conj()
        rows.append(
            arm_rows(
                data,
                args.sample_rates[k],
                args.input_center_minus_bin_zero[k],
                sss,
                pn,
                args.center_bins[k],
                args.bandwidth,
                args.guard,
                args.cfo_span,
                args.cfo_step,
                args.score_gate,
            )
        )
    bank = prefix_bank(rows[0], pn)
    report = {
        "source_slice_sha256": hashes,
        "parameters": {k: v for k, v in vars(args).items() if k not in ("iq", "sss", "output")},
        "acquired_per_band": [len(v) for v in rows],
        "prefix_bank": [
            {
                "length": length,
                "bits": count,
                "packed_hex": packed.hex(),
                "source_start_samples_60m": starts,
            }
            for (length, count, packed), starts in bank.items()
        ],
        "tail_frames": [],
    }
    for start, cfo, scores, row in rows[1]:
        report["tail_frames"].append(
            {
                "start_sample_60m": start,
                "cfo_hz": cfo,
                "sync_correlations": scores,
                "candidates": transferred_candidates(row, bank, pn),
                "shifted_resource_candidates": transferred_candidates(row, bank, pn, shift=1),
                "flipped_prefix_candidates": transferred_candidates(
                    row, bank, pn, flip_prefix=True
                ),
            }
        )
    args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
