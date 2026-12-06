"""Show independent local timing slopes alongside each one-second timing fit."""
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

import replay


def main():
    rows=replay.rows(replay.OUT/"rates.csv")
    fig,axes=plt.subplots(2,3,figsize=(12,6.5),sharex=True,sharey=True,layout="constrained")
    for ax,r in zip(axes.flat,rows,strict=True):
        name=r["recording"];clk=int(r["clock"])
        folder=replay.REPORTS/name
        report=replay.sealed(folder,json.loads((folder/"sha256.json").read_text()),"full/velocity-diagnostics.json")
        clock=next(c for c in report["clocks"] if c["clock"]==clk)
        slots=[s for s in clock["slots"] if "delay_ns" in s]
        t=np.array([s["time_s"] for s in slots]);y=np.array([s["delay_ns"] for s in slots])
        dv=lambda x,acc:(x-.5)*acc
        mid=float(r["rate_mps"]);a=float(r["accel_mps2"])
        line=np.linspace(t.min(),t.max(),151)
        cen=dv(line,a)
        low,hi=[dv(line,float(r[c])) for c in ("accel_ci_low","accel_ci_high")]
        ax.fill_between(line,np.minimum(low,hi),np.maximum(low,hi),color="#70bea9",alpha=.38,
                        label="95% timing-fit interval")
        ax.plot(line,cen,lw=2.2,color="#187f70",label="Full fitted slope")
        epochs=[];rates=[]
        for start in np.arange(0,1,.1):
            take=(t>=start)&(t<start+.1)
            if take.sum()<12 or np.ptp(t[take])<.05:continue
            mean=np.mean(t[take])
            X=np.column_stack((np.ones(take.sum()),t[take]-mean))
            slope=np.linalg.lstsq(X,y[take],rcond=None)[0][1]
            epochs.append(mean);rates.append(-replay.C_LIGHT*1e-9*slope-mid)
        ax.scatter(epochs,rates,s=19,color="#243f60",label="Local 100 ms timing slopes",zorder=3)
        ax.axhline(0,color="#68717a",lw=.6)
        ax.set_title(f"{name}   ·   {a:.1f} m/s²",loc="left",fontsize=10)
        ax.grid(alpha=.15);ax.spines[["top","right"]].set_visible(False)
        ax.set_xlim(0,1)
    axes[0,0].legend(loc="upper left",fontsize=8,frameon=False)
    fig.supylabel("Timing-derived range rate relative to the midpoint (m/s)")
    fig.supxlabel("Time from capture start (s)")
    fig.suptitle("Change in the timing-derived rate within each one-second capture",weight="bold")
    fig.savefig(replay.OUT/"within-second-rates.png",dpi=155)


if __name__=="__main__": main()
