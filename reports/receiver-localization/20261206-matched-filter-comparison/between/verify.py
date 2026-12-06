"""Independently join available held rows and group paired changes by orbit candidates and cycle."""
from collections import defaultdict
import csv
import json
from pathlib import Path

import numpy as np

OUT=Path(__file__).resolve().parent
REF=OUT.parent/"between-reference"


def rows(path):
    with path.open() as f:return list(csv.DictReader(f))


def main():
    expected=set()
    for rec in json.loads((REF/"held-rows.json").read_text()):
        for slot,fold in zip(rec["slots"],rec["folds"],strict=True):
            expected.add((rec["recording"],int(rec["clock"]),int(fold),int(slot)))
    actual={(x["recording"],int(x["clock"]),int(x["fold"]),int(x["slot"])) for x in rows(OUT/"held-rows.csv")}
    assert actual==expected and len(actual)==23047
    pf=rows(OUT/"scans.csv")
    reference=rows(REF/"per-scan.csv")
    ids=sorted({x["recording"] for x in pf})
    ids_by_label={};parent=np.arange(len(ids))
    def root(i):
        while parent[i]!=i:i=parent[i]
        return i
    baseline=[x for x in pf if x["method"]=="fullsamp07"]
    for x in baseline:
        idx=ids.index(x["recording"])
        for key in [x["cycle"],x["norad"]]:
            if key in ids_by_label:parent[root(idx)]=root(ids_by_label[key])
            ids_by_label[key]=idx
    cluster=np.array([root(i) for i in range(len(ids))])
    groups=np.unique(cluster)
    indices=np.random.default_rng(20261206).choice(groups,(3000,len(groups)))
    draw=[np.concatenate([np.flatnonzero(cluster==g) for g in ix]) for ix in indices]
    results={}
    for kind in ("state_pf","carrier_pf"):
        for other in ("post_fullsamp07","post_ekf"):
            rs={x["recording"]:x for x in reference if x["method"]==other}
            ps={x["recording"]:x for x in pf if x["method"]==kind and x["phase"]=="post"}
            assert set(rs)==set(ps)==set(ids)
            deltas=[];pt=[];mean=[]
            for name in ids:
                a,b=ps[name],rs[name]
                assert a["held"]==b["frames"]
                counts=np.array([int(a[f"all{i}_qualified"]) for i in range(4)])
                assert counts.tolist()==[int(b[f"all_total{i}"]) for i in range(4)]
                dh=np.array([int(a[f"all{i}_hits"])-int(b[f"all_hits{i}"]) for i in range(4)])
                deltas.append(np.r_[dh,counts])
                pt.append([[float(v[k]) for k in ("pos_m","vel_mps")] for v in (a,b)])
            deltas=np.array(deltas);pt=np.array(pt)
            def paired(ix):
                a=deltas[ix].sum(0)
                pp=100*a[:4]/a[4:]
                d=np.median(pt[ix],axis=0)
                return np.r_[d[0]-d[1],pp[0],pp[0]-pp[1:].mean()]
            result=np.array([paired(i) for i in draw])
            results[kind+"_minus_"+other]=dict(observed=paired(np.arange(len(ids))).tolist(),ci=np.quantile(result,[.025,.975],axis=0).T.tolist())
    ess=[float(r["effective_after"]) for r in rows(OUT/"fold-states.csv") if r["method"]=="state_pf"]
    payload=dict(verified_held_rows=len(actual),clusters=len(groups),fields=["delta_median_position_m","delta_median_velocity_mps","delta_target_sign_agreement_pp","delta_target_minus_mean_controls_pp"],
                 ess_median=float(np.median(ess)),ess_below_ten=sum(v<10 for v in ess),comparisons=results)
    (OUT/"paired-check.json").write_text(json.dumps(payload,indent=2)+"\n")


if __name__=="__main__":main()
