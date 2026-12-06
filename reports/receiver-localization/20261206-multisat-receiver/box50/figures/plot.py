"""Evaluate paired receiver errors and uncertainty for estimates in the known square."""
import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D

HERE=Path(__file__).resolve().parent
BASE=HERE.parent
N=np.array([1,2,4,8,16])
X=np.arange(len(N))
COLORS={"Box center":"#5b6472","Gaussian":"#33699a","Student":"#b44f26"}


def load(path, boxes):
    with path.open() as f:
        rows=list(csv.DictReader(f))
    required={"repeat","case","n","error_km","area90_km2","covered90","center_error_km"}
    assert required<=set(rows[0]),f"Missing columns {required-set(rows[0])}"
    arrays={k:np.full((256,8,5),np.nan) for k in required-{"repeat","case","n"}}
    for r in rows:
        index=(int(r["case"]),int(r["repeat"]),N.tolist().index(int(r["n"])))
        assert np.isnan(arrays["error_km"][index]),index
        for k in arrays:
            raw=r[k]
            x=(raw.lower()=="true") if raw.lower() in ("true","false") else float(raw)
            arrays[k][index]=x
    assert all(np.isfinite(v).all() for v in arrays.values())
    baseline=np.hypot(boxes["truth_east_km"],boxes["truth_north_km"]).T[...,None]
    assert np.allclose(arrays["center_error_km"],baseline,atol=.04),np.max(np.abs(baseline-arrays["center_error_km"]))
    assert np.all((arrays["area90_km2"]>0)&(arrays["area90_km2"]<=2500.01))
    assert np.all(np.isin(arrays["covered90"],[0,1]))
    assert np.all((arrays["error_km"]>=0)&(arrays["error_km"]<=71))
    return arrays


def clustered_interval(site_means,indices):
    return np.percentile(site_means[indices].mean(axis=1),[2.5,97.5],axis=0).T


def evaluate(models):
    samples=np.random.default_rng(406504).integers(0,256,size=(1500,256))
    baseline=next(iter(models.values()))["center_error_km"]
    results={"Box center":[]}
    all_models={"Box center":dict(error_km=baseline),**models}
    for name,r in all_models.items():
        err=r["error_km"]
        assert np.allclose(baseline.mean(),r.get("center_error_km",baseline).mean(),atol=.04)
        result=[]
        improves=err<baseline
        reduction=baseline-err
        ci_beats=clustered_interval(improves.mean(axis=1),samples)
        ci_gain=clustered_interval(reduction.mean(axis=1),samples)
        for j,n in enumerate(N):
            e=err[:,:,j]
            stat=dict(n=int(n),samples=e.size,median_km=float(np.median(e)),p90_km=float(np.percentile(e,90)),
                rms_km=float(np.sqrt(np.mean(e**2))),mean_km=float(e.mean()),
                within5=float(np.mean(e<=5)),within10=float(np.mean(e<=10)),
                median_paired_gain_km=float(np.median(reduction[:,:,j])),
                mean_paired_gain_km=float(reduction[:,:,j].mean()),mean_gain_95_ci_km=ci_gain[j].tolist(),
                beats_center=float(improves[:,:,j].mean()),beats_center_95_ci=ci_beats[j].tolist())
            if "area90_km2" in r:
                cov=r["covered90"][:,:,j]
                areas=r["area90_km2"][:,:,j]
                stat.update(median_area90_km2=float(np.median(areas)),
                    coverage90=float(cov.mean()),
                    coverage90_95_ci=clustered_interval(cov.mean(axis=1),samples).tolist(),
                    area90_p10_p90_km2=np.percentile(areas,[10,90]).tolist())
            result.append(stat)
        results[name]=result
    return results


def style():
    plt.rcParams.update({"font.size":11,"font.family":"DejaVu Sans","axes.titlesize":13,
        "axes.labelcolor":"#203643","axes.titlecolor":"#203643","text.color":"#203643",
        "axes.spines.top":False,"axes.spines.right":False,"axes.edgecolor":"#bec6c9",
        "xtick.color":"#344f5a","ytick.color":"#344f5a","figure.facecolor":"white",
        "grid.color":"#c9d5da","grid.alpha":.6,"axes.axisbelow":True})


def rows_to_series(summary,name,variable):
    return np.array([r[variable] for r in summary[name]])


def make_plots(models,s):
    style()
    f,axes=plt.subplots(2,2,figsize=(11.9,7.5))
    f.subplots_adjust(left=.079,right=.975,top=.785,bottom=.105,wspace=.23,hspace=.46)
    f.text(.077,.962,"How much does RF improve on a 50 × 50 km starting box?",size=20,weight="bold")
    f.text(.078,.912,"2,048 sequences at 256 locations • 50 km east–west and north–south • receiver uniformly placed within box",
        size=11.1)
    handles=[]
    for name in s:
        color=COLORS[name]
        baseline=name=="Box center"
        for ax,key in [(axes[0,0],"median_km"),(axes[0,1],"p90_km"),(axes[1,0],"within10")]:
            arr=rows_to_series(s,name,key)
            if key=="within10": arr*=100
            ax.plot(X,arr,color=color,marker=None if baseline else "o",ms=5.5,
                    lw=1.7 if baseline else 2.4,ls="--" if baseline else "-")
        handles.append(Line2D([],[],color=color,lw=2,marker=None if baseline else "o",
                label=name if baseline else name+" posterior mean",ls="--" if baseline else "-"))
        if not baseline:
            ci=rows_to_series(s,name,"beats_center_95_ci")*100
            values=rows_to_series(s,name,"beats_center")*100
            axes[1,1].plot(X,values,marker="o",color=color,lw=2.4,ms=5.5)
            axes[1,1].fill_between(X,ci[:,0],ci[:,1],color=color,alpha=.13)
    f.legend(handles=handles,loc="upper left",bbox_to_anchor=(.067,.888),frameon=False,ncol=3,
             borderaxespad=0,columnspacing=2.0)
    for ax,title,ylabel in [(axes[0,0],"Median receiver error","km"),(axes[0,1],"90th-percentile receiver error","km"),
                            (axes[1,0],"Estimates within 10 km of the receiver","% of sequences"),
                            (axes[1,1],"Estimates closer than the box center","% of paired sequences")]:
        ax.set_title(title,loc="left",pad=7,weight="bold",size=12.3)
        ax.set_ylabel(ylabel)
        ax.set_xticks(X,N)
        ax.margins(x=.035,y=.13)
        ax.grid(axis="y")
    for ax in axes[1]: ax.set_xlabel("Distinct satellites")
    axes[1,1].axhline(50,color="#929b9d",ls=":",zorder=0)
    f.text(.078,.023,"Bands show 95% intervals from resampling whole sites. The same box and RF sequence are used at every observation count.",fontsize=9.5)
    f.savefig(HERE/"box-localization.png",dpi=175)
    plt.close(f)


def conditional_checks(models):
    result={}
    for name,r in models.items():
        e,b,a=(r[k][:,:,-1].ravel() for k in ("error_km","center_error_km","area90_km2"))
        site={}
        for label,ix in [("within 10 km",b<=10),("10 to 20 km",(b>10)&(b<=20)),("over 20 km",b>20)]:
            site[label]=dict(sequences=int(ix.sum()),median_center_error_km=float(np.median(b[ix])),
                median_rf_error_km=float(np.median(e[ix])),fraction_beating_center=float(np.mean(e[ix]<b[ix])),
                mean_paired_improvement_km=float(np.mean(b[ix]-e[ix])))
        groups=[]
        for ix in np.array_split(np.argsort(a),4):
            groups.append(dict(sequences=len(ix),area90_min_km2=float(np.min(a[ix])),area90_max_km2=float(np.max(a[ix])),
                median_error_km=float(np.median(e[ix])),within10=float(np.mean(e[ix]<=10))))
        result[name]=dict(actual_offset_groups=site,inferred_area_quartiles=groups)
    return result


def make_uncertainty_plot(models,s):
    f,axes=plt.subplots(1,2,figsize=(11.7,4.35))
    f.subplots_adjust(left=.08,right=.98,top=.735,bottom=.195,wspace=.27)
    f.text(.077,.94,"How much of the starting box is still plausible?",size=20,weight="bold")
    f.text(.077,.875,"Each region contains 90% of the fitted position probability. The full starting box covers 2,500 km².",size=11)
    for name in models:
        c=COLORS[name]
        axes[0].plot(X,rows_to_series(s,name,"median_area90_km2"),color=c,marker="o",label=name,lw=2.3)
        axes[1].plot(X,rows_to_series(s,name,"coverage90")*100,color=c,marker="o",lw=2.3)
        ci=rows_to_series(s,name,"coverage90_95_ci")*100
        axes[1].fill_between(X,ci[:,0],ci[:,1],alpha=.11,color=c)
    for ax in axes:
        ax.set_xticks(X,N);ax.set_xlabel("Distinct satellites");ax.margins(x=.04);ax.grid(axis="y")
    axes[0].axhline(2250,color=COLORS["Box center"],ls="--",lw=1.5,label="90% of uniform box")
    axes[1].axhline(90,color=COLORS["Box center"],ls="--",lw=1.5)
    axes[0].set_title("Median area of the 90% region",loc="left",weight="bold")
    axes[1].set_title("How often the region contained truth",loc="left",weight="bold")
    axes[0].set_ylabel("km²");axes[1].set_ylabel("% of sequences")
    axes[0].set_ylim(0,2550);axes[1].set_ylim(min(82, min(100*min(rows_to_series(s,name,"coverage90_95_ci")[:,0]) for name in models)-2),99)
    axes[0].legend(frameon=False,fontsize=9,loc="lower left")
    f.text(.077,.035,"Coverage uses hidden simulated receiver locations. Shaded bands reflect site-to-site sampling uncertainty.",size=9.5)
    f.savefig(HERE/"box-uncertainty.png",dpi=175)
    plt.close(f)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--gaussian",type=Path,default=BASE/"gaussian.csv")
    p.add_argument("--student",type=Path,default=BASE/"student/estimates.csv")
    p.add_argument("--gaussian-only",action="store_true")
    args=p.parse_args()
    with np.load(BASE/"boxes.npz") as z:
        boxes=dict(z)
    models={"Gaussian":load(args.gaussian,boxes)}
    if not args.gaussian_only:
        models["Student"]=load(args.student,boxes)
    s=evaluate(models)
    (HERE/"results.json").write_text(json.dumps(s,indent=2)+"\n")
    (HERE/"conditional.json").write_text(json.dumps(conditional_checks(models),indent=2)+"\n")
    make_plots(models,s)
    make_uncertainty_plot(models,s)
    print(json.dumps({n:[(round(r["median_km"],2),round(r["p90_km"],2)) for r in a] for n,a in s.items()},indent=2))

if __name__=="__main__": main()
