"""Independent local FULLSAMP07 observations from four disjoint quarters of each clip."""
import csv
import hashlib
import os
import sys
import subprocess
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent
ARCHIVE = OUT.parents[1] / "20261205-fullsamp07-alternate"
CAUSAL = OUT.parents[1] / "20261205-fullsamp07-causal/frames"
sys.path[:0] = [str(ARCHIVE / "source"), str(ARCHIVE / "source/src")]
from tools.rooftop_burst_replay import fullsamp07_alternate as selector


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def save(path, rows):
    with path.open("w") as f:
        w = csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def roster():
    archived = {(r["recording"], r["clock"]):r for r in read(ARCHIVE/"roster.csv")}
    candidates = []
    for row in read(CAUSAL/"coverage.csv"):
        if row["cohort"] != "prior" or int(row["paired"]) == 0:
            continue
        with np.load(row["clock_input"]) as z:
            blocks = (z["time_s"]*4).astype(int)
            if min(np.sum(z["clean"] & (blocks==i)) for i in range(4)) < 24:
                continue
        candidates.append(archived[row["recording"],row["clock"]] | row)
    ordered = sorted(candidates,key=lambda r:hashlib.sha256(
        ("quarter-orbit-v1/"+r["name"]).encode()).digest())
    keep, cycles, ids = [], set(), set()
    for r in ordered:
        if r["cycle"] in cycles or r["norad"] in ids:
            continue
        keep.append(r)
        cycles.add(r["cycle"])
        ids.add(r["norad"])
        if len(keep)==16:
            break
    assert len(keep)==16
    return keep


def load(r):
    with (np.load(r["clock_input"]) as z, np.load(r["native_path"]) as first,
          np.load(r["rf_path"]) as second):
        for key in ("fold","slot","counter8","time_s"):
            np.testing.assert_array_equal(z[key], first[key])
            np.testing.assert_array_equal(z[key], second[key])
        for path, key in ((r["native_path"], "native_sha"), (r["rf_path"], "rf_sha")):
            assert hashlib.sha256(Path(path).read_bytes()).hexdigest()==r[key]==str(z[key])
        soft = np.stack((first["soft"][:,0],second["sss_bounded"]),axis=1)
        states = z["states"][z["arms"].tolist().index("protected")]
        return {k:z[k] for k in ("fold","slot","counter8","time_s","clean")}, soft, states


def local_fit(arg):
    r, k = arg
    cache = OUT / "local" / (r["name"][:-4]+f"-f{k}.npz")
    if cache.is_file():
        return
    z, soft, _ = load(r)
    times = z["time_s"]
    block = (times*4).astype(int)
    states = np.full((4,3,3),np.nan)
    train_counts = []
    for b in range(4):
        choose = z["clean"] & (z["fold"]!=k) & (block==b)
        train_counts.append(int(choose.sum()))
        if choose.sum() < 18:
            continue
        # Translate native receiver times to this quarter's local midpoint for the fit.
        centered = times[choose]-(b+.5)/4
        millis = np.rint((centered + .5)*480_000_000).astype("i8")//480_000
        trial = selector.fit(r["recording"], centered, millis, soft[choose])
        if trial["winner"]>=0:
            states[b] = trial["states"][trial["winner"]]
    np.savez(cache,states=states,train_counts=train_counts)


if __name__=="__main__":
    workers=int(os.environ.get("FILTER_WORKERS",6))
    if len(sys.argv)>1:
        jobs = [(r,k) for r in read(OUT/"roster.csv") for k in range(4)]
        for job in jobs[int(sys.argv[1])::workers]:
            local_fit(job)
    else:
        save(OUT/"roster.csv",roster())
        (OUT/"local").mkdir(exist_ok=True)
        children=[subprocess.Popen([sys.executable,__file__,str(i)]) for i in range(workers)]
        assert all(x==0 for x in [p.wait() for p in children])
