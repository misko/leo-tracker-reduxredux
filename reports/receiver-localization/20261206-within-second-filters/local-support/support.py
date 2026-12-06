"""Count disjoint, clip-local train/hold observation opportunities across frozen physical clocks."""
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
ARCHIVE = ROOT / "20261205-fullsamp07-alternate"
WINDOW_MS = (50, 100, 200, 250, 500)


def opportunities(ticks, folds, width_ms):
    bins = 1000 // width_ms
    assert bins*width_ms == 1000
    counts = np.bincount(4 * (ticks // (width_ms*480000)) + folds, minlength=4*bins).reshape(bins, 4)
    assert counts.sum() == len(ticks)
    total = counts.sum(axis=1)
    # A particular local state can be trained by each of four leave-one-fold-out fits.
    eligible = (total[:, None] - counts >= 18) & (counts >= 2)
    ok = eligible.all(axis=1)
    return dict(
        clock_windows=int(ok.sum()),
        windows_with_any_fold=int(eligible.any(axis=1).sum()),
        usable_physical_frames=int(total[ok].sum()),
        after_first_window_usable_frames=int(total[ok][1:].sum()),
        envelope=','.join(str(int(n)) for n in total),
    )


def summarize(rows, width):
    byrec = defaultdict(list)
    for r in rows:
        byrec[r["recording"]].append(r["clock_windows"])
    counts = np.array([max(s) for s in byrec.values()])
    clocks = np.array([r["clock_windows"] for r in rows])
    return dict(scans=len(byrec), clocks=len(rows), bins_per_second=1000//width,
                scans_any=int((counts >= 1).sum()), scans_two=int((counts >= 2).sum()),
                scans_three=int((counts >= 3).sum()), scans_all=int((counts == 1000//width).sum()),
                clocks_two=int((clocks >= 2).sum()),
                scan_window_count_quantiles=np.quantile(counts,[0,.1,.5,.9,1]).tolist(),
                total_clean_frames=sum(r["clean_frames"] for r in rows),
                frames_in_qualifying_windows=sum(r["usable_physical_frames"] for r in rows),
                frames_in_qualifying_windows_after_a_previous_one=sum(r["after_first_window_usable_frames"] for r in rows))


def main():
    manifest=ARCHIVE/"roster.csv"
    assert hashlib.sha256(manifest.read_bytes()).hexdigest()==json.loads((ARCHIVE/"enrollment.json").read_text())["roster_sha256"]
    with manifest.open() as f:
        roster=list(csv.DictReader(f))
    with (ROOT/"20261205-fullsamp07-causal/frames/coverage.csv").open() as f:
        associated={(r["recording"],r["clock"]) for r in csv.DictReader(f) if r["cohort"]=="prior" and int(r["paired"])>0}
    rows=[]
    for r in roster:
        with np.load(ARCHIVE/"clocks"/r["name"]) as z:
            assert str(z["recording"]) == r["recording"] and int(z["clock"]) == int(r["clock"])
            clean=z["clean"]
            ticks = np.rint(z["time_s"][clean]*480000000).astype(np.int64)
            assert np.all((ticks>=0) & (ticks<480000000))
            fold=z["fold"][clean].astype(int)
            for ms in WINDOW_MS:
                rows.append(dict(recording=r["recording"],clock=r["clock"],causal=(r["recording"],r["clock"]) in associated,
                                 window_ms=ms,clean_frames=len(fold),**opportunities(ticks, fold, ms)))
    with (OUT/"per-clock.csv").open("w") as f:
        w=csv.DictWriter(f, fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    summary={cohort:{ms:summarize([r for r in rows if r["window_ms"]==ms and (cohort=="all" or r["causal"])],ms)
                     for ms in WINDOW_MS} for cohort in ("all","position_associated")}
    (OUT/"support.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps({k:{ms:[v["scans"],v["scans_two"],v["scans_three"],v["scans_all"]] for ms,v in vv.items()}
                      for k,vv in summary.items()},indent=2))


if __name__ == "__main__":
    main()
