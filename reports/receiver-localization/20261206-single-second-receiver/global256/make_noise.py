"""Export real, paired frame-clock errors for an unknown-site simulation."""
import csv
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr

OUT=Path(__file__).resolve().parent
sys.path.insert(0,str(OUT.parent/"rates"))
import replay


def stable(name):
    return hashlib.sha256(name.encode("ascii")).digest()


def write(name,rows):
    with (OUT/name).open("w") as f:
        writer=csv.DictWriter(f,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)


def main():
    observations=replay.rows(replay.OUT/"earlier-validation.csv")
    by_sat=defaultdict(list)
    for row in observations:
        by_sat[int(row["norad"])].append(row)
    # Choose partition before inspecting any errors. Deterministically select an
    # actual observed clock for each spacecraft for balanced sensitivity checks.
    sats=sorted(by_sat,key=lambda k:stable(f"receiver-global256-v1/split/{k}"))
    ns=len(sats)
    assert ns==132
    selections={s:min(v,key=lambda r:stable(f"receiver-global256-v1/representative/{s}/{r['recording']}/{r['clock']}"))
        for s,v in by_sat.items()}
    out=[]
    older=replay.rows(replay.RESEARCH/"20261205-radial-velocity-accuracy/previous/one-second-scans.csv")
    hashes={r["burst"]:r["seal_sha256"] for r in older}
    for i,sat in enumerate(sats):
        split="calibration" if i<ns//2 else "test"
        for r in by_sat[sat]:
            rec=r["recording"]; folder=replay.REPORTS/rec
            seals=replay.sealed(folder,{"sha256.json":hashes[rec]},"sha256.json")
            d=replay.sealed(folder,seals,"full/velocity-diagnostics.json")
            c=next(c for c in d["clocks"] if c["clock"]==int(r["clock"]))
            o=c["orbit"]; fit=c["fields"]["delay_ns"]["orders"]["quadratic"]
            assert o["norad"]==sat and o["status"]=="position_candidate" and d["epoch_s"]==.5
            rv=-replay.C_LIGHT*1e-9*fit["midpoint_slope"]
            ra=-replay.C_LIGHT*1e-9*fit["midpoint_curvature"]
            reference_v=o["range_rate_mps"];reference_a=o["range_accel_mps2"]
            np.testing.assert_allclose([rv,ra],[float(r["raw_mps"]),float(r["accel_mps2"])],rtol=0,atol=1e-9)
            n=len(by_sat[sat])
            out.append(dict(norad=sat,split=split,recording=rec,clock=int(r["clock"]),
                midpoint_utc_ns=o["midpoint_utc_ns"],raw_rate_mps=rv,raw_accel_mps2=ra,
                tle_rate_mps=reference_v,tle_accel_mps2=reference_a,
                rate_error_mps=rv-reference_v,accel_error_mps2=ra-reference_a,
                rows_for_spacecraft=n,within_spacecraft_weight=1/n,
                within_split_weight=1/n/(ns//2),representative=int(r==selections[sat])))
    ordered=sorted(out,key=lambda r:(r["norad"],r["recording"],r["clock"]))
    write("noise.csv",ordered)
    representatives=[r for r in ordered if r["representative"]]
    write("noise-per-spacecraft.csv",representatives)
    summary={}
    for arm in ("pooled","calibration","test"):
        subset=[r for r in representatives if arm=="pooled" or r["split"]==arm]
        mat=np.array([[r["rate_error_mps"],r["accel_error_mps2"]] for r in subset])
        summary[arm]=dict(spacecraft=len(subset),clocks=sum(1 for r in out if arm=="pooled" or r["split"]==arm),
            rate=replay.distribution(mat[:,0]),accel=replay.distribution(mat[:,1]),
            covariance=np.cov(mat.T).tolist(),spearman=float(spearmanr(*mat.T).statistic),
            unsigned_rate_above_1kmps=int((abs(mat[:,0])>1000).sum()))
    assert not ({r["norad"] for r in out if r["split"]=="calibration"} & {r["norad"] for r in out if r["split"]=="test"})
    (OUT/"noise-summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary,indent=2))


if __name__=="__main__":main()
