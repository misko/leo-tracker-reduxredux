"""Confirmation comparisons and grid sensitivity on held RF-identified groups."""
import csv
import json
from collections import defaultdict
from pathlib import Path
import numpy as np

OUT=Path(__file__).resolve().parent
ROOT=OUT.parent
BASE="orbit-n4096-a0.05-r1"
CV="linear-n4096-a0.05-r1"


def read(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def summarize(rows,ix):
    p=np.array([[float(r[k]) for k in ("pos_m","vel_mps","rf_mid_pos_m","rf_mid_vel_mps")] for r in rows])
    h=np.array([[int(r[f"all{j}_hits"]) for j in range(4)] for r in rows])
    q=np.array([[int(r[f"all{j}_qualified"]) for j in range(4)] for r in rows])
    positions=np.median(p[ix],axis=-2)
    pct=100*h[ix].sum(axis=-2)/q[ix].sum(axis=-2)
    return np.concatenate((positions,pct[...,0:1],(pct[...,0]-pct[...,1:].mean(axis=-1))[...,None]),axis=-1)


def main():
    raw=read(OUT/"per-config-scan.csv")
    loc=defaultdict(dict)
    part={r["recording"]:r for r in read(ROOT/"partition.csv") if "between" in r["roles"].split(",")}
    for row in raw:
        if row["split"]=="confirmation":loc[row["config"],row["scramble"],row["phase"]][row["recording"]]=row
    reference=read(ROOT.parent/"20261206-matched-filter-comparison/between/scans.csv")
    for r in reference:
        rec=r["recording"]
        if part[rec]["split"]=="confirmation" and r["method"]=="fullsamp07":
            loc["FULLSAMP07","state_pf","post"][rec]=r
    ids=sorted(loc[BASE,"state_pf","post"])
    groups=defaultdict(list)
    for i,r in enumerate(ids):groups[part[r]["group"]].append(i)
    rg=np.random.default_rng(619369)
    g=list(groups.values())
    draws=rg.integers(0,len(g),(5000,len(g)))
    sizes={len(x) for x in g}
    homogeneous=len(sizes)==1
    if homogeneous:
        idx=np.asarray(g)[draws].reshape(len(draws),-1)
    else:
        idx=[np.concatenate([g[k] for k in draw]) for draw in draws]
    selected=json.loads((OUT/"selected.json").read_text())
    jobs=[]
    for ep,cfg in selected.items():
        phase="pre" if ep=="pre_velocity" else "post"
        jobs.append((ep+"_vs_default",(cfg,"state_pf",phase),(BASE,"state_pf",phase)))
        jobs.append((ep+"_repeat_minus_primary",(cfg,"state_pf_replica",phase),(cfg,"state_pf",phase)))
        if phase=="post":
            jobs.append((ep+"_vs_fullsamp07",(cfg,"state_pf",phase),("FULLSAMP07","state_pf",phase)))
    jobs.append(("default_orbit_minus_CV",(BASE,"state_pf","pre"),(CV,"state_pf","pre")))
    result={}
    for name,ka,kb in jobs:
        assert set(loc[ka])==set(ids)==set(loc[kb])
        a,b=[[loc[k][i] for i in ids] for k in (ka,kb)]
        d=summarize(a,np.arange(len(ids)))-summarize(b,np.arange(len(ids)))
        if homogeneous: samples=summarize(a,idx)-summarize(b,idx)
        else:
            samples=np.array([summarize(a,ix)-summarize(b,ix) for ix in idx])
        ci=np.quantile(samples,[.025,.975],axis=0).T
        result[name]={c:[float(v),float(l),float(h)] for c,v,(l,h) in zip(("pos_m","vel_mps","rf_mid_pos_m","rf_mid_vel_mps","target_pp","target_minus_control_pp"),d,ci)}
    (OUT/"paired-confirmation.json").write_text(json.dumps(dict(scans=len(ids),groups=len(groups),selected=selected,intervals=result),indent=2)+"\n")
    print("groups",len(groups),"selections",selected)


if __name__=="__main__":
    main()
