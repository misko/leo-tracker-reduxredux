"""Select profiles on development scans, then evaluate locked choices on held scans."""
import csv
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import sweep as s


def get(role):
    data=[]
    for rec in sorted(s.split_rows(role)):
        data.extend(s.local.read(s.OUT/role/(rec+".csv")))
    return data


def report(rows):
    n=np.array([[float(r[k]) for k in (
        "hits","w1_hits","w2_hits","w3_hits","den0","den1","den2","den3","mid_hits","mid_den","low_hits","low_den",
        "position_m","velocity_mps","brier_sum","frames","refreshed_frames","mean_particles")] for r in rows])
    sums=n.sum(axis=0)
    rates=100*sums[:4]/sums[4:8]
    d=dict(target_pct=rates[0],control_adjusted_pct=rates[0]-rates[1:].mean(),wrong_pct=rates[1:].tolist(),
           mid_pct=100*sums[8]/sums[9],low_pct=100*sums[10]/sums[11],
           position_m=np.median(n[:,12]),velocity_mps=np.median(n[:,13]),brier=sums[14]/sums[4],
           scans=len(rows),frames=int(sums[15]),qualified=int(sums[4]),refreshed=int(sums[16]),
           mean_particles=sums[17]/len(n))
    return d


def dev():
    rows=get("development")
    summaries=[]
    for phase in s.PHASES:
        for c in s.GRID:
            rc=[r for r in rows if r["phase"]==phase and r["setting"]==s.name(c)]
            summaries.append(dict(phase=phase,setting=s.name(c),prefix=c[0],spread=c[1],likelihood=c[2],shell=c[3],force=c[4],**report(rc)))
    s.baseline.save(s.OUT/"development.csv",summaries)
    selected={p:max((r for r in summaries if r["phase"]==p),key=lambda r:r["control_adjusted_pct"])["setting"] for p in s.PHASES}
    (s.OUT/"selection.json").write_text(json.dumps(selected,indent=2)+"\n")
    print(selected)


def fullsamp(role,phase):
    names=s.split_rows(role)
    src=s.local.read(s.MATCH/"per-scan.csv")
    method="fullsamp07" if phase=="offline" else "fullsamp07_prior_quarters"
    rows=[]
    for r in src:
        if r["recording"] in names and r["method"]==method:
            rows.append(dict(recording=r["recording"],hits=r["hit0_0"],**{f"w{k}_hits":r[f"hit{k}_0"] for k in range(1,4)},
                **{f"den{k}":r[f"qualified{k}_0"] for k in range(4)},mid_hits=r["hit0_2"],mid_den=r["qualified0_2"],
                low_hits=r["hit0_1"],low_den=r["qualified0_1"],position_m=r["position_m"],velocity_mps=r["velocity_mps"],
                brier_sum=0,frames=r["frames"],refreshed_frames=0,mean_particles=0))
    return rows


def intervals(a,b):
    a=sorted(a,key=lambda r:r["recording"]);b=sorted(b,key=lambda r:r["recording"])
    assert [r["recording"] for r in a]==[r["recording"] for r in b]
    rng=np.random.default_rng(7025)
    take=rng.integers(len(a),size=(3000,len(a)))
    def bs(rows):
        hits=np.array([[float(r[x]) for x in ("hits","w1_hits","w2_hits","w3_hits")] for r in rows])
        den=np.array([[float(r[f"den{k}"]) for k in range(4)] for r in rows])
        rates=100*hits[take].sum(1)/den[take].sum(1)
        err=np.array([[float(r[k]) for k in ("position_m","velocity_mps")] for r in rows])
        return np.column_stack((rates[:,0],rates[:,0]-rates[:,1:].mean(1),np.median(err[take],axis=1)))
    return dict(zip(("target_pp","adjusted_pp","position_m","velocity_mps"),np.quantile(bs(a)-bs(b),[.025,.975],axis=0).T.tolist(),strict=True))


def confirm():
    selected=json.loads((s.OUT/"selection.json").read_text())
    report_file=dict(configurations=len(s.GRID),selection=selected,development={},confirmation={})
    for role in ("development","confirmation"):
        data=get(role)
        for phase in s.PHASES:
            ref=fullsamp(role,phase)
            tuned=[r for r in data if r["phase"]==phase and r["setting"]==selected[phase]]
            default=[r for r in data if r["phase"]==phase and r["setting"]==s.name(s.DEFAULT)]
            out=dict(fullsamp07=report(ref),default=report(default),tuned=report(tuned),
                     tuned_minus_default_ci95=intervals(tuned,default),tuned_minus_fullsamp_ci95=intervals(tuned,ref))
            out["fullsamp07"].pop("brier")
            report_file[role][phase]=out
    (s.OUT/"summary.json").write_text(json.dumps(report_file,indent=2)+"\n")
    with (s.OUT/"confirmation.csv").open("w") as f:
        results=[dict(phase=ph,model=m,**d) for ph,rr in report_file["confirmation"].items() for m,d in rr.items() if m in ("default","tuned","fullsamp07")]
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in results for k in r)))
        w.writeheader();w.writerows(results)
    print(json.dumps(report_file["confirmation"],indent=2))


def plot():
    src=s.local.read(s.OUT/"development.csv"); summary=json.loads((s.OUT/"summary.json").read_text())
    fig,axes=plt.subplots(1,2,figsize=(9.2,3.9),layout="constrained")
    for ax,phase in zip(axes,s.PHASES):
        d=[r for r in src if r["phase"]==phase and r["force"]=="orbital" and r["shell"]=="3"]
        for n,color in zip((48,96,192),("#a16a22","#157971","#4e548e"),strict=True):
            for scale,m in zip((0,.25,1),("s","^","o")):
                bank=[r for r in d if int(r["prefix"])==n and float(r["spread"])==scale]
                x=[float(r["likelihood"]) for r in bank]; y=[float(r["control_adjusted_pct"]) for r in bank]
                ax.plot(x,y,marker=m,color=color,alpha=.75,lw=1)
            ax.plot([],[],label=f"{n} training frames",color=color)
        ax.set(xscale="log",xticks=[.25,2,8],xticklabels=["0.25","2","8"],xlabel="Likelihood multiplier",
               title=phase.title()+" within one second")
        ax.spines[["top","right"]].set_visible(False)
        ax.grid(alpha=.18)
    axes[0].set_ylabel("Held agreement above wrong placements (pp)")
    axes[0].legend(frameon=False,fontsize=8)
    for marker,text in (("s","Family centers only"),("^","Quarter spread"),("o","Original spread")):
        axes[1].plot([],[],marker=marker,color="#636667",linestyle="none",label=text)
    axes[1].legend(frameon=False,fontsize=8)
    fig.suptitle("Particle filter sweep on ten development scans",weight="bold")
    fig.savefig(s.OUT/"development-sweep.png",dpi=160)

def controls():
    selected=json.loads((s.OUT/"selection.json").read_text())
    candidates=get("confirmation")
    fixed=[]
    for r in sorted(s.split_rows("confirmation")):
        fixed.extend(s.local.read(s.OUT/"controls"/(r+".csv")))
    table=[]
    for ph in s.PHASES:
        profile=next(c for c in s.GRID if s.name(c)==selected[ph])
        n,scale,beta,shells,dyn=profile
        locked=[r for r in candidates if r["phase"]==ph and r["setting"]==s.name(profile)]
        controls=[("selected",profile),("frozen_weights",(n,scale,0,shells,dyn)),
                  ("straight_line",(n,scale,beta,shells,"linear"))]
        for label,c in controls:
            rows=locked if label=="selected" else [r for r in fixed if r["phase"]==ph and r["setting"]==s.name(c)]
            out=dict(phase=ph,arm=label,**report(rows),selected_minus_arm_ci=intervals(locked,rows))
            table.append(out)
    (s.OUT/"force-and-weight-controls.json").write_text(json.dumps(table,indent=2)+"\n")
    s.baseline.save(s.OUT/"force-and-weight-controls.csv",table)
    for r in table:
        print(r["phase"],r["arm"],r["target_pct"],r["velocity_mps"],r["selected_minus_arm_ci"]["target_pp"])


if __name__=="__main__":
    {"select":dev,"confirm":confirm,"plot":plot,"controls":controls}[sys.argv[1]]()
