"""Plot and bootstrap the held probabilities by recording."""
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
import numpy as np

OUT=Path(__file__).resolve().parent


def read(name):
    with (OUT/name).open() as f:
        return list(csv.DictReader(f))


def main():
    detail=read("per-scan.csv")
    bands=read("per-band.csv")
    methods=("FULLSAMP07","EKF","PF","PF-full-training-refresh")
    names=("FULLSAMP07","EKF","Previous PF","Refreshed PF")
    colors=("#203e60","#bc571b","#11796e","#825590")
    rows={m:sorted((r for r in detail if r["method"]==m),key=lambda r:r["recording"])
          for m in set(r["method"] for r in detail)}
    confirmation=[r["recording"] for r in rows["PF"]]
    for records in rows.values():
        assert [r["recording"] for r in records]==confirmation
    rng=np.random.default_rng(2607)
    draw=rng.integers(0,len(confirmation),(5000,len(confirmation)))

    def column(model,key):
        return np.array([float(r[key]) for r in rows[model]])
    def pooled(model, metric):
        mass=column(model,"qualified")
        return (mass*column(model,metric))[draw].sum(1)/mass[draw].sum(1)
    def rate(model):
        return column(model,"correct")[draw].sum(1)/column(model,"qualified")[draw].sum(1)
    intervals={m:np.quantile(pooled(m,"band")-pooled(m,"global_rate"),[.025,.975]).tolist() for m in methods}
    for name in ("PF-all","PF-weighted-middle","PF-weighted-all"):
        intervals[f"{name}_agreement_delta_pp"]=np.quantile((rate(name)-rate("PF"))*100,[.025,.975]).tolist()
    for m in ("PF","PF-full-training-refresh"):
        intervals[m+"_band_vote_minus_native"]=np.quantile(pooled(m,"band_and_vote")-pooled(m,"native_brier"),[.025,.975]).tolist()
    (OUT/"intervals.json").write_text(json.dumps(intervals,indent=2)+"\n")
    fig,axes=plt.subplots(1,2,figsize=(11.4,4.6),gridspec_kw={"width_ratios":[1.42,1]},layout="constrained")
    a,b=axes
    ticks=np.arange(6)
    labels=["0–15\nLSB 0","16–27","28–42","43–51","52–62","63\nMSB 63"]
    for j,(m,color) in enumerate(zip(methods,colors,strict=True)):
        data=[r for r in bands if r["method"]==m]
        a.plot(ticks+.03*(j-1.5),[float(r["observed"])*100 for r in data],marker="o",ms=4.5,label=names[j],c=color,ls="--" if j==3 else "-")
        select=next(r for r in read("summary.csv") if r["method"]==m)
        b.plot([float(select["global_rate"]),float(select["band"])],[j,j],color=color,lw=2.5)
        b.scatter(float(select["global_rate"]),j,s=75,facecolor="white",edgecolor=color,zorder=3)
        b.scatter(float(select["band"]),j,s=75,color=color,zorder=3)
        if m.startswith("PF"):
            b.scatter(float(select["native_brier"]),j,s=65,marker="x",color=color)
    a.set(xticks=ticks,xticklabels=labels,ylim=(46,86),ylabel="Agreement with held RF sign (%)",xlabel="Bit range in each XYZ coordinate")
    a.axhline(50,color="#555555",lw=1,ls="--")
    a.legend(loc="lower right",frameon=False,ncol=2,fontsize=8)
    b.set(yticks=range(len(methods)),yticklabels=names,xlim=(.183,.31),xlabel="Brier score  (lower is better)",ylim=(3.5,-.65))
    b.plot([],[],marker="o",markerfacecolor="white",color="#555",ls="none",label="One confidence per method")
    b.plot([],[],marker="o",color="#555",ls="none",label="Confidence by bit range")
    b.plot([],[],marker="x",color="#555",ls="none",label="Raw particle vote")
    b.legend(loc="upper right",fontsize=8,frameon=False)
    for ax in axes:
        ax.spines[["top","right"]].set_visible(False)
        ax.grid(axis="y" if ax==a else "x",alpha=.17)
    a.set_title("Which signs did the trajectories predict?",loc="left")
    b.set_title("How accurate were the probabilities?",loc="left")
    fig.suptitle("Predicting RF signs on six reserved one-second recordings",weight="bold")
    fig.savefig(OUT/"held-confidence.png",dpi=160)


if __name__=="__main__":
    main()
