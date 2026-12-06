"""Paired split scores showing the effect of increasing EKF prediction covariance."""
import csv
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

root=Path(__file__).resolve().parent
with (root/"group-results.csv").open() as f: report=list(csv.DictReader(f))
scores={(r["phase"],r["split"],r["config"]):r for r in report}
fig,axes=plt.subplots(1,3,figsize=(10.8,4.0))
fig.subplots_adjust(left=.08,right=.98,top=.76,bottom=.27,wspace=.22)
fig.suptitle("Increasing the EKF’s weight on new RF observations",fontweight="bold",fontsize=15,y=.97)
fig.text(.5,.85,"Change in held XYZ sign agreement relative to baseline covariance, by scan cohort",ha="center",fontsize=10)
for ax,phase,title in zip(axes,("inside_forward","inside_complete","after_return"),("Within clip · forward","Within clip · offline smoother","After next sighting"),strict=True):
    for split,style,col in (("development","--","#7f858b"),("confirmation","-","#00716f")):
        vals=[float(scores[phase,split,f"p30_v3_q0.05_g1_i{factor}_orbit"]["agreement_pct"]) for factor in (1,4,16)]
        y=[v-vals[0] for v in vals]
        ax.plot([0,1,2],y,color=col,marker="o",linestyle=style,label=split.title())
    ax.set(title=title,ylim=(-.1,1.85))
    ax.set_xticks([0,1,2],["1×","4×","16×"])
    ax.set_xlabel("Prior covariance multiplier")
    ax.grid(axis="y",alpha=.2)
    ax.spines[["right","top"]].set_visible(False)
axes[0].set_ylabel("Change (percentage points)")
handles,labels=axes[0].get_legend_handles_labels()
fig.legend(handles,labels,loc="lower center",bbox_to_anchor=(.5,.02),ncol=2,frameon=False)
fig.savefig(root/"covariance-inflation.png",dpi=165)
