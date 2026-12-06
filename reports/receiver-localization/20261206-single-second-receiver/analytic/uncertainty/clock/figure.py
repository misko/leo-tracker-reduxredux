"""Plot leave-fold-out clock perturbations against whole-burst sampling intervals."""
import csv
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.lines import Line2D

OUT=Path(__file__).resolve().parent


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def main():
    folds=read(OUT/"fold-timing.csv")
    clocks=read(OUT.parents[2]/"rates/rates.csv")
    fig,axes=plt.subplots(1,2,figsize=(9.5,4.5),sharey=True,layout="constrained")
    for ax,prefix,field,unit in zip(axes,("rate","accel"),("rate_mps","accel_mps2"),("m/s","m/s²"),strict=True):
        for i,clock in enumerate(clocks):
            value=float(clock[field])
            matching=[r for r in folds if r["recording"]==clock["recording"]]
            ax.plot([float(clock[f"{prefix}_ci_{k}"])-value for k in ("low","high")],[i,i],linewidth=3.2,color="#719093")
            for j,r in enumerate(matching):
                ax.scatter(float(r[field])-value,i+(j-1.5)*.067,s=19,c="#9f411e",zorder=3)
        ax.axvline(0,color="#444",linestyle="--",linewidth=.8)
        ax.set_xlabel("Difference from whole-second fit ("+unit+")")
        ax.set_title("Midpoint range rate" if prefix=="rate" else "Range acceleration")
        ax.spines[["top","right"]].set_visible(False)
    axes[0].set_yticks(range(len(clocks)),labels=[r["recording"].split("T")[1] for r in clocks])
    axes[0].invert_yaxis()
    fig.legend(handles=[Line2D([],[],marker="o",ls="",c="#9f411e",label="Four fits, each omitting one XYZ frame fold"),
                        Line2D([],[],c="#719093",lw=3,label="95% timing interval from frame-block resampling")],
               loc="outside lower center",ncol=2,frameon=False,fontsize=9)
    fig.suptitle("How sensitive is the frame-clock measurement to the held rows?",weight="bold")
    fig.savefig(OUT/"clock-folds.png",dpi=155)


if __name__=="__main__":main()
