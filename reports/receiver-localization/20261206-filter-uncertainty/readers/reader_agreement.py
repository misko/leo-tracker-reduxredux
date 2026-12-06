"""Measure concordance of the two RF readers at the nominal and control placements."""

import csv
from pathlib import Path
import sys

import numpy as np


OUTPUT = Path(__file__).resolve().parent
RESEARCH = OUTPUT.parents[1]
KALMAN = RESEARCH / "20261206-within-second-filters/kalman"
MATCHED = RESEARCH / "20261206-matched-filter-comparison/inside/outputs"
SPLIT = RESEARCH / "20261206-filter-sweep/partition.csv"
sys.path.insert(0, str(KALMAN))
import local

BANDS = {"0-15": slice(0, 16), "16-42": slice(16, 43), "43-63": slice(43, 64), "0-63": slice(None)}
PLACEMENTS = ("target", "following_symbol", "displaced_342us", "displaced_620us")


def write_csv(path, rows):
    with path.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def main():
    reserved = {
        row["recording"] for row in local.read(SPLIT)
        if row["split"] == "confirmation" and "inside" in row["roles"]
    }
    rows = []
    n_frames = 0
    for row in local.read(KALMAN / "roster.csv"):
        if row["recording"] not in reserved:
            continue
        frames, soft, _ = local.load(row)
        with np.load(MATCHED / row["name"]) as baseline:
            selected = np.searchsorted(frames["slot"], baseline["slot"])
            for field in ("slot", "counter8", "fold"):
                np.testing.assert_array_equal(frames[field][selected], baseline[field])
        n_frames += len(selected)
        for bits, indices in BANDS.items():
            primary, secondary = np.moveaxis(soft[selected, :, :, :, indices], 1, 0)
            strong = (abs(primary) >= 0.55) & (abs(secondary) >= 0.55)
            concordant = np.signbit(primary) == np.signbit(secondary)
            hits = (strong & concordant).sum(axis=(0, 2, 3))
            counts = strong.sum(axis=(0, 2, 3))
            for placement, hit, count in zip(PLACEMENTS, hits, counts, strict=True):
                rows.append(dict(recording=row["recording"], frames=len(selected), bits=bits,
                                 placement=placement, concordant=int(hit), both_strong=int(count)))
    if n_frames != 2730 or len(reserved) != 6:
        raise ValueError("Reserved cohort no longer matches the frozen benchmark")
    write_csv(OUTPUT / "per-scan.csv", rows)
    summary = []
    for bits in BANDS:
        for placement in PLACEMENTS:
            scans = [r for r in rows if r["bits"] == bits and r["placement"] == placement]
            hit = sum(r["concordant"] for r in scans)
            count = sum(r["both_strong"] for r in scans)
            summary.append(dict(bits=bits, placement=placement, concordant=hit, both_strong=count,
                                agreement_pct=round(100 * hit / count, 4)))
    write_csv(OUTPUT / "counts.csv", summary)


if __name__ == "__main__":
    main()
