"""Paired scan distributions and capture-cycle clustered RF sign comparison."""

import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT=Path(__file__).resolve().parent


def rows(p):
    with p.open() as stream:
        return list(csv.DictReader(stream))


def bootstrap_band(clocks, band):
    aggregates = {}
    for row in clocks:
        val=aggregates.setdefault(row["cycle"], np.zeros((2,4),dtype=np.int64))
        for k in range(4):
            val[0,k]+=int(row[f"{band}_{k}_net"])
            val[1,k]+=int(row[f"{band}_{k}_n"])
    data=np.stack(list(aggregates.values()))
    rng=np.random.default_rng(20261206)
    # Exactly the same resampled acquisition cycles for all four placements.
    sampled=rng.multinomial(len(data), np.full(len(data),1/len(data)), size=10000)
    total=np.einsum("sc,cij->sij",sampled,data)
    draws=100*total[:,0]/total[:,1]
    mean=100*data[:,0].sum(0)/data[:,1].sum(0)
    return dict(delta_pp=mean.tolist(), interval95=np.percentile(draws,[2.5,97.5],axis=0).tolist(),
                target_minus_mean_wrong_pp=float(mean[0]-mean[1:].mean()),
                target_minus_mean_wrong_interval95=np.percentile(draws[:,0]-draws[:,1:].mean(1),[2.5,97.5]).tolist())


def main():
    clocks=rows(OUT/"clocks.csv")
    scans=rows(OUT/"scans.csv")
    summary={tag:bootstrap_band(clocks,tag) for tag in ("all","low")}
    (OUT/"capture-cycle-bootstrap.json").write_text(json.dumps(summary,indent=2)+"\n")
    fig,axes=plt.subplots(1,3,figsize=(14.3,4.35),layout="constrained")
    colors=("#176079","#b34d21")
    names=("FULLSAMP07 winner","Weighted candidate mean")
    for ax,key,title,units in zip(axes,("pos_m","vel_mps"),("3D position","3D velocity"),("m","m/s")):
        for model,name,color in zip(("fullsamp07","candidate_mixture"),names,colors):
            values=np.sort([float(r[f"{model}_{key}"]) for r in scans])
            cum=np.arange(1,len(values)+1)/len(values)*100
            ax.step(values,cum,where="post",color=color,lw=2,label=name)
        ax.set_xscale("log")
        ax.set_title(title,loc="left",weight="bold")
        ax.set_xlabel(f"Scan median discrepancy from causal TLE ({units})")
        ax.set_yticks([0,25,50,75,100])
        ax.set_ylim(-2,102)
        ax.grid(axis="y",alpha=.25)
        ax.spines[["top","right"]].set_visible(False)
    axes[0].set_ylabel("Cumulative share of scans (%)")
    axes[0].legend(frameon=False,loc="lower right",fontsize=9)
    ax=axes[-1]
    values=np.asarray(summary["all"]["delta_pp"])
    intervals=np.asarray(summary["all"]["interval95"])
    ax.errorbar(values,np.arange(4),xerr=[values-intervals[0],intervals[1]-values],
                capsize=3,color=colors[0],fmt="o")
    ax.axvline(0,c="grey",ls="--",lw=1)
    ax.set_title("Held-frame bit voting",weight="bold",loc="left")
    ax.set_yticks(np.arange(4),labels=["Target","Next symbol","+342 µs","+620 µs"])
    ax.set_ylim(3.65,-.65)
    ax.set_xlabel("Agreement change (percentage points)\n95% interval by capture cycle")
    ax.spines[["top","right"]].set_visible(False)
    fig.suptitle("One-second trajectory candidates on 206 rooftop scans, 89,575 random held frames",fontsize=15,weight="bold")
    fig.savefig(OUT/"candidate-mixture.png",dpi=170)
    plt.close(fig)


if __name__=="__main__":
    main()
