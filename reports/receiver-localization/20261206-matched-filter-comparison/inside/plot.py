"""Display each one-second scan with its original matched held frames."""
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

out = Path(__file__).resolve().parent
with (out/"per-scan.csv").open() as f:
    rows = list(csv.DictReader(f))
models = [("fullsamp07","FULLSAMP07 · whole clip"),
          ("pf_smooth","Particle bank · final weights"),
          ("rts","Kalman smoother · whole clip"),
          ("fullsamp07_prior_quarters","FULLSAMP07 · earlier quarters"),
          ("pf_forward","Particle filter · earlier frames"),
          ("ekf_prior","Kalman filter · earlier quarters")]
fig, axes = plt.subplots(1,3, figsize=(12,4.0),sharey=True)
fig.subplots_adjust(left=.246,right=.98,top=.80,bottom=.22,wspace=.18)
fig.suptitle("Inside each one-second recording",weight="bold",fontsize=16)
fig.text(.59,.865,"16 recordings · small dots are individual scans · diamonds are medians across scans",
         ha="center",size=10)
for j,(name,label) in enumerate(models):
    group=[r for r in rows if r["method"]==name]
    colour="#166f69" if j<3 else "#396899"
    values=([100*int(r["hit0_0"])/int(r["qualified0_0"]) for r in group],
            [float(r["position_m"])/1000 for r in group],
            [float(r["velocity_mps"]) for r in group])
    for ax, series in zip(axes, values, strict=True):
        ax.scatter(series,j+np.linspace(-.15,.15,len(series)),c=colour,alpha=.45,s=16,linewidths=0)
        ax.scatter(np.median(series),j,c=colour,edgecolors="white",linewidths=.65,s=66,marker="D")
axes[0].set_yticks(np.arange(len(models)),[label for _,label in models])
axes[0].invert_yaxis()
for ax,lab in zip(axes,("Agreement with held XYZ signs (%)","3D position difference (km)","3D velocity difference (m/s)"),strict=True):
    ax.set_xlabel(lab)
    ax.axhline(2.5,color="#a4adb3",ls=":",lw=.8)
    ax.grid(axis="x",alpha=.16)
    ax.spines[["right","top","left"]].set_visible(False)
    ax.tick_params(axis="y",length=0)
for ax in axes[1:]:
    ax.set_xscale("log")
fig.text(.60,.045,"Position and velocity use the same causal TLE assigned to each scan.",ha="center",size=9)
fig.savefig(out/"inside-comparison.png",dpi=165)
