"""Paired scan-level inference for independent orbital coast and recursive EKF."""
import csv
import json
from pathlib import Path
import numpy as np

OUT=Path(__file__).resolve().parent
with (OUT/"per-scan.csv").open() as f:
    rows=list(csv.DictReader(f))
ids=sorted({r["recording"] for r in rows})
bykey={(r["recording"],r["method"]):r for r in rows}
folds=json.loads((OUT/"fold-states.json").read_text())
source={r["recording"]:r["previous"] for r in folds}
parents=list(range(len(ids)))
def root(i):
    while parents[i]!=i:
        parents[i]=parents[parents[i]]
        i=parents[i]
    return i
seen={}
for i,rec in enumerate(ids):
    for token in (("norad",bykey[rec,"post_fullsamp07"]["norad"]),
                  ("cycle",rec.split("-")[0]),("cycle",source[rec].split("-")[0])):
        parents[root(seen.setdefault(token,i))]=root(i)
groups=[np.flatnonzero([root(i)==g for i in range(len(ids))]) for g in sorted({root(i) for i in range(len(ids))})]
rng=np.random.default_rng(756219)
index=[np.concatenate([groups[j] for j in draw]) for draw in rng.integers(len(groups),size=(3000,len(groups)))]
def stats(table,i):
    return np.r_[np.median(table[i,:4],axis=0),100*table[i,4].sum()/table[i,5].sum()]
def paired(first,second):
    tables=[np.array([[float(bykey[rec,m][key]) for key in ("rf_mid_position_m","rf_mid_velocity_mps","pos_m","vel_mps","all_hits0","all_total0")] for rec in ids]) for m in (first,second)]
    idx=np.arange(len(ids))
    boot=np.array([stats(tables[1],i)-stats(tables[0],i) for i in index])
    return dict(delta=(stats(tables[1],idx)-stats(tables[0],idx)).tolist(),ci95=np.percentile(boot,[2.5,97.5],axis=0).T.tolist())
result=dict(scans=len(ids),clusters=len(groups),columns=["RF_mid_pos_m","RF_mid_vel_mps","held_TLE_pos_m","held_TLE_vel_mps","held_sign_pp"])
for left,right in (("coast_fullsamp07","coast_gravity"),("coast_gravity","coast_ekf"),("post_fullsamp07","post_ekf")):
    result[f"{right}_minus_{left}"]=paired(left,right)
(OUT/"paired.json").write_text(json.dumps(result,indent=2)+"\n")
