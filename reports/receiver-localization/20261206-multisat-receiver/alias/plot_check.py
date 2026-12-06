"""Compare point errors and independently quantify global-search convergence."""
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from run_robust import METHODS,distance_km

OUT=Path(__file__).resolve().parent
COLORS=["#777579","#21799a","#bd6320","#166945"]
LABELS=["Top RF branch, Gaussian core scale", "Top RF branch, Gaussian sample covariance",
        "Top RF branch, Student", "All RF branches, Student"]


def read(stem):
    with (OUT/(stem+".csv")).open() as f:
        return {(int(r["site"]),int(r["n"]),r["method"]):r for r in csv.DictReader(f)}


def main():
    rows=read("robust-plus")
    finer=read("grid-convergence-plus")
    fig,axes=plt.subplots(1,3,figsize=(12,4),sharey=True)
    summary={}
    for n,ax in zip((4,8,16),axes,strict=True):
        summary[n]={}
        for method,color,label in zip(METHODS,COLORS,LABELS,strict=True):
            vals=np.array([float(rows[i,n,method]["error_km"]) for i in range(256)])
            ax.step(np.sort(vals),np.arange(1,257)/256,where="post",label=label,color=color,
                    linewidth=1.9,linestyle="--" if method=="top-gaussian" else "-")
            displacements=[]
            for key,r in finer.items():
                if key[1:]!=(n,method):
                    continue
                old=rows[key]
                displacements.append(distance_km(*map(float,[old["lat"],old["lon"],r["lat"],r["lon"]])))
            summary[n][method]=dict(error_km_median_p90=np.quantile(vals,[.5,.9]).tolist(),
                   n_finer_grid=len(displacements),finer_grid_point_shift_km_median_p90_max=np.quantile(displacements,[.5,.9,1]).tolist())
        ax.set_title(f"{n} observed spacecraft")
        ax.set_xscale("log")
        ax.set_xlim(1,1e4)
        ax.set_ylim(0,1.005)
        ax.set_xlabel("Receiver position error (km)")
        ax.grid(alpha=.23)
    axes[0].set_ylabel("Fraction of 256 simulated receivers")
    fig.suptitle("Receiver errors when the strongest RF trajectory can be an alias",fontweight="bold",fontsize=15)
    fig.legend(*axes[0].get_legend_handles_labels(),loc="lower center",bbox_to_anchor=(.5,-.01),ncol=2,frameon=False)
    fig.subplots_adjust(bottom=.27,top=.81,wspace=.13,left=.067,right=.985)
    fig.savefig(OUT/"receiver-errors-by-branch.png",dpi=165)
    (OUT/"checks.json").write_text(json.dumps(summary,indent=2)+"\n")


if __name__=="__main__":
    main()
