"""Plot paired filtering effects and resample connected satellite/cycle groups."""
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

HERE=Path(__file__).resolve().parent
rows=list(csv.DictReader((HERE/"scores.csv").open()))
base=[r for r in rows if r["variant"]=="fs07"]
names=["ekf","velocity_only"]
labels=["Full position and velocity update","Velocity update only"]
colors=["#0c796e","#bf6a25"]
parent=list(range(len(base)))


def root(i):
    while parent[i]!=i:
        i=parent[i]
    return i


def metrics(b,c):
    pos_delta=np.median(c[:,0])-np.median(b[:,0])
    vel_delta=np.median(c[:,1])-np.median(b[:,1])
    rf_delta=100*(c[:,2].sum()-b[:,2].sum())/b[:,3].sum()
    return [pos_delta,vel_delta,rf_delta]


associated={}
for i,r in enumerate(base):
    for val in [("orbit",r["spacecraft"]),("cycle",r["recording"].split("-")[0])]:
        parent[root(i)]=root(associated.setdefault(val,i))
ids=np.array([root(i) for i in range(len(base))])
clusters=[np.flatnonzero(ids==v) for v in np.unique(ids)]
rng=np.random.default_rng(20261206)
draws=[np.concatenate([clusters[q] for q in row])
       for row in rng.integers(len(clusters),size=(4000,len(clusters)))]
result=dict(clusters=len(clusters),scans=len(base),fields=["3D position m","3D velocity m/s","RF agreement percentage points"])
fig,axs=plt.subplots(1,3,figsize=(12,4.75),layout="constrained")
for j,name in enumerate(names):
    ordered=[r for r in rows if r["variant"]==name]
    assert [r["recording"] for r in base]==[r["recording"] for r in ordered]
    a,b=[np.array([[float(r[k]) for k in ("pos","vel","all_0_hits","all_0_qual")] for r in source])
         for source in (base,ordered)]
    delta=b-a
    delta[:,2]*=100/a[:,3]
    draws_v=np.array([metrics(a[ix],b[ix]) for ix in draws])
    result[name]=dict(estimate=metrics(a,b),ci95=np.percentile(draws_v,[2.5,97.5],axis=0).tolist(),
                      median_scan_delta=np.median(delta[:,:3],axis=0).tolist(),
                      closer=np.sum(delta[:,:2]<0,axis=0).tolist())
    for col,ax in enumerate(axs):
        vals=np.sort(delta[:,col])
        ax.step(vals,np.arange(1,len(vals)+1)/len(vals)*100,where="post",lw=2,
                label=labels[j],color=colors[j])
for ax,title,units in zip(axs,["3D position discrepancy","3D velocity discrepancy","Held target sign agreement"],
                          ["Change vs FULLSAMP07 (m)","Change vs FULLSAMP07 (m/s)","Change vs FULLSAMP07 (percentage points)"]):
    ax.axvline(0,ls="--",lw=1,color="#555555")
    ax.set(title=title,xlabel=units,ylim=(0,101),yticks=np.arange(0,101,20))
    ax.grid(alpha=.2)
    ax.spines[["top","right"]].set_visible(False)
axs[0].set_xscale("symlog",linthresh=5)
axs[1].set_xscale("symlog",linthresh=.2)
axs[0].set_ylabel("Fraction of repeat scans (%)")
axs[0].legend(loc="lower right",fontsize=8)
fig.suptitle("Effect of carrying a filtered orbit into the next rooftop scan\n54 repeat scans · 24,602 randomly held frames",fontsize=14)
fig.savefig(HERE/"paired-filter-effects.png",dpi=180)
(HERE/"paired-bootstrap.json").write_text(json.dumps(result,indent=2)+"\n")
