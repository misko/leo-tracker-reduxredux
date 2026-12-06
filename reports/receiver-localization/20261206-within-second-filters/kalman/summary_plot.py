"""Plot matched-quarter outcomes and estimate between-recording uncertainty."""
from pathlib import Path
import csv
import json
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

root=Path(__file__).resolve().parent
names=dict(fullsamp07="FULLSAMP07 full second",same_quarter="This quarter's local fit",
           prior_quarter="Previous quarter forecast",ekf_prior="Forward Kalman forecast",
           rts="Whole-clip Kalman smoother")
colors=["#18736b","#427fb7","#7b6171","#c46820","#97531e"]
def read(name):
    with (root/name).open() as file:
        return list(csv.DictReader(file))

q=read("per-quarter.csv")
p=read("per-scan.csv")
fig,ax=plt.subplots(figsize=(8,3.9))
fig.subplots_adjust(top=.76,left=.12,right=.68,bottom=.17)
values={}
for (name,label),color in zip(names.items(),colors,strict=True):
    view=[r for r in q if r["model"]==name]
    points=[]
    for n in (2,3,4):
        selected=[r for r in view if int(r["quarter"])==n]
        frac=sum(int(r["all0_hits"]) for r in selected)/sum(int(r["all0_total"]) for r in selected)
        points.append(round(100*frac,5))
    values[name]=points
    ax.plot([2,3,4],points,marker="o",lw=1.9,color=color,label=label)
fig.suptitle("Can earlier evidence predict bits later in the same burst?",fontweight="bold",y=.96)
fig.text(.5,.83,"16 one-second rooftop recordings · 7,202 common randomly held frames",ha="center")
ax.set_ylabel("Agreed qualified XYZ signs (%)")
ax.set_xlabel("Held frame's time inside recording (ms)")
ax.set_xticks([2,3,4],["250–500","500–750","750–1000"])
ax.legend(bbox_to_anchor=(1.02,.5),loc="center left",frameon=False,fontsize=9)
ax.spines[["top","right"]].set_visible(False)
ax.grid(axis="y",alpha=.2)
fig.savefig(root/"within-clip-kalman.png",dpi=180)
(root/"quarter-summary.json").write_text(json.dumps(values,indent=2)+"\n")
ids=sorted({r["recording"] for r in p})
lookup={(r["model"],r["recording"]):r for r in p}
sample=np.random.default_rng(7014).integers(0,len(ids),(10000,len(ids)))
results={}
for variant,ref in (("ekf_prior","prior_quarter"),("rts","fullsamp07"),("same_quarter","fullsamp07")):
    def val(model):
        a=np.array([[float(lookup[model,i][k]) for k in ["all0_hits","all0_total","pos","vel"]] for i in ids])
        g=a[sample,:]
        return np.column_stack((100*g[:,:,0].sum(1)/g[:,:,1].sum(1),np.median(g[:,:,2],axis=1),np.median(g[:,:,3],axis=1)))
    results[variant+"-minus-"+ref]=np.percentile(val(variant)-val(ref),[2.5,97.5],axis=0).T.tolist()
(root/"paired-bootstrap.json").write_text(json.dumps(dict(columns=["agreement_pp","TLE_position_m","TLE_velocity_mps"], intervals=results),indent=2)+"\n")
