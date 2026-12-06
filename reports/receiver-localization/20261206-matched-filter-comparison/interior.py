"""Evaluate the RF-only coasts inside the unobserved interval against the source's frozen orbit."""
import csv
import hashlib
import json
import sys
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
BASE = ROOT.parent / "20261205-fullsamp07-causal"
sys.path[:0] = [str(BASE/"frames"), str(ROOT.parent/"20261206-fullsamp07-orbit-filters/kalman")]
from compare import ecef, parse_element_sets
from run import propagate

FRACTIONS = np.array([.25,.5,.75,1.])
COMPONENTS = ("x","y","z","vx","vy","vz")


def key(row):
    return row["recording"], int(row["clock"]), int(row["fold"])


def read_table(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def save_table(path, rows):
    with path.open("w") as stream:
        w=csv.DictWriter(stream, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def run():
    frozen = [json.loads(line) for line in (BASE/"links/associations.jsonl").read_text().splitlines()]
    refs = {(r["recording"],int(r["clock"])):r for r in frozen}
    table = json.loads((ROOT/"between-reference/fold-states.json").read_bytes())
    coasts = {m:{key(r):r for r in table if r["method"]==m}
              for m in ("coast_fullsamp07", "coast_gravity","coast_ekf")}
    pf = {(key(r),float(r["fraction"])):np.array([float(r[c]) for c in COMPONENTS]) for r in
          read_table(ROOT/"between/gap-path.csv") if r.get("method","state_pf")=="state_pf"}
    assert all(set(s)==set(coasts["coast_ekf"]) for s in coasts.values())
    assert set(pf)=={(k,f) for k in coasts["coast_ekf"] for f in FRACTIONS}

    @lru_cache
    def reference(current, prior):
        src, dst = refs[prior],refs[current]
        assert src["element_sha256"] == dst["element_sha256"]
        assert max(src["collected_utc_ns"],src["element_epoch_utc_ns"]) < src["before_arm_utc_ns"]
        origin = src["midpoint_utc_ns"]
        span_ns = dst["midpoint_utc_ns"]-origin
        query = origin+np.rint(span_ns*FRACTIONS).astype("i8")
        dt = (query-origin)*1e-9
        assert all((dt[:3] > .5) & (dt[:3] < span_ns*1e-9-.5))
        track = json.loads(Path(src["track_path"]).read_bytes())
        element = "\n".join(track["tle"][f] for f in ("name","line1","line2"))+"\n"
        assert hashlib.sha256(element.encode("ascii")).hexdigest()==src["element_sha256"]
        pos,vel = ecef(parse_element_sets(element),query)
        return dt,np.column_stack((pos,vel))

    fold_errors = []
    for k, ker in coasts["coast_ekf"].items():
        dt, truth = reference(k[:2],(ker["previous"],int(ker["prior_clock"])))
        targets = {}
        for name, states in coasts.items():
            row = states[k]
            p,v,a = np.asarray(row["prior_state"])
            if name == "coast_fullsamp07":
                t = dt[:,None]
                track = np.column_stack((p+t*v+.5*t*t*a,v+t*a))
            else:
                track = np.stack([propagate(np.r_[p,v],np.eye(6),t)[0] for t in dt])
            np.testing.assert_allclose(track[-1],np.asarray(row["state"])[:2].ravel(),rtol=0,atol=.00005)
            targets[name] = track
        targets["state_pf"] = np.stack([pf[k,f] for f in FRACTIONS])
        for method,track in targets.items():
            residual = track-truth
            for i,f in enumerate(FRACTIONS):
                fold_errors.append(dict(recording=k[0],clock=k[1],fold=k[2],fraction=f,
                                        elapsed_s=dt[i],method=method,
                                        pos_m=float(np.linalg.norm(residual[i,:3])),
                                        vel_mps=float(np.linalg.norm(residual[i,3:])),
                                        **dict(zip(COMPONENTS, residual[i],strict=True))))
    assert len(fold_errors)==199*4*4
    save_table(ROOT/"gap-interior-fold-errors.csv",fold_errors)
    scans = defaultdict(list)
    for r in fold_errors: scans[r["recording"],r["method"],r["fraction"]].append(r)
    samples = [dict(recording=scan,method=m,fraction=f,
                **{c:float(np.median([r[c] for r in sub])) for c in ["elapsed_s","pos_m","vel_mps",*COMPONENTS]})
               for (scan,m,f),sub in scans.items()]
    save_table(ROOT/"gap-interior-scans.csv",samples)
    methods = sorted({r["method"] for r in samples})
    summary = []
    for m in methods:
        for f in FRACTIONS:
            sub=[r for r in samples if r["method"]==m and r["fraction"]==f]
            assert len(sub)==50
            summary.append(dict(method=m, fraction=f, scans=len(sub),
                median_elapsed_s=float(np.median([r["elapsed_s"] for r in sub])),
                **{c:float(np.median([r[c] for r in sub])) for c in ("pos_m","vel_mps")},
                **{"p90_"+c:float(np.percentile([r[c] for r in sub],90)) for c in ("pos_m","vel_mps")}))
    save_table(ROOT/"gap-interior-summary.csv",summary)
    print(*[r for r in summary if r["fraction"]==.5],sep="\n")


if __name__=="__main__":
    run()
