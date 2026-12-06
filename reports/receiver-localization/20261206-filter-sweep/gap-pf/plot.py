"""Show the complete development grid for the gap-state particle filter."""
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT=Path(__file__).resolve().parent
with (OUT/"metrics.csv").open() as f:
    rows={r["config"]:r for r in csv.DictReader(f) if r["split"]=="development" and r["phase"]=="post"}
ns=[256,1024,4096]
qs=[.005,.05,.5]
rs=[.25,1.,4.]
metric="all_target_minus_control_pp"
panels=np.array([[[float(rows[f"orbit-n{n}-a{q:g}-r{r:g}"][metric]) for n in ns] for q in qs] for r in rs])
fig,axes=plt.subplots(1,3,figsize=(10,4.35),sharey=True)
fig.subplots_adjust(top=.77,bottom=.22,wspace=.17,left=.1,right=.89)
fig.suptitle("Tuning the particle filter on 33 rooftop revisits",weight="bold",fontsize=16)
fig.text(.5,.85,"After the returning RF observation · target sign agreement minus the mean at three wrong placements (pp)",
         ha="center",size=10)
for ax,values,r in zip(axes,panels,rs,strict=True):
    im=ax.imshow(values,cmap="viridis",vmin=panels.min(),vmax=panels.max(),aspect="auto")
    ax.set(xticks=range(len(ns)),xticklabels=ns,yticks=range(len(qs)),yticklabels=[f"{q:g}" for q in qs],
           title=f"Measurement SD × {r:g}",xlabel="Particles")
    for i,j in np.ndindex(values.shape):
        c="black" if values[i,j]>(panels.min()+.52*np.ptp(panels)) else "white"
        ax.text(j,i,f"{values[i,j]:.2f}",ha="center",va="center",color=c,weight="bold")
axes[0].set_ylabel("Process acceleration SD (m/s²)")
fig.colorbar(im,cax=fig.add_axes([.91,.22,.015,.55]),label="Percentage points")
fig.text(.5,.05,"Fixed original random frame folds. Confirmation identities were reserved for scoring the locked choices.",
         ha="center",size=9)
fig.savefig(OUT/"gap-pf-grid.png",dpi=165)
