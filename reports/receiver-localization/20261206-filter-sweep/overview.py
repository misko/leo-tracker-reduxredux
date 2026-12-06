"""Summarize development-selected models on common confirmation observations."""
import csv
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT=Path(__file__).resolve().parent


def read(p):
    with p.open() as f:
        return list(csv.DictReader(f))


def document(name):
    return json.loads((ROOT/name).read_bytes())


def run():
    ekf=document("ekf/summary.json")
    inside=document("inside-pf/summary.json")["confirmation"]
    gap=read(ROOT/"gap-pf/metrics.csv")
    selected_gap=document("gap-pf/selected.json")
    def get_gap(config,phase):
        return next(r for r in gap if (r["config"],r["phase"],r["split"],r["scramble"])==
                    (config,phase,"confirmation","state_pf"))
    all_rows=[]
    def add(phase,method,configuration,n,frames,sign,p,v):
        all_rows.append(dict(phase=phase,method=method,configuration=configuration,scans=n,held_frames=frames,
                             qualified_sign_agreement_percent=float(sign),
                             median_position_vs_reference_m=float(p),median_velocity_vs_reference_mps=float(v)))
    for name in ("inside_forward","inside_complete","after_return"):
        for variant,key in (("default","default_scores"),("tuned","selected_scores"),("batch","FULLSAMP07_scores")):
            d=ekf[name][key]["confirmation"]
            add(name,"FULLSAMP07" if variant=="batch" else "EKF",variant,
                d["scans"],d["frames"],d["agreement_pct"],d["pos_m"],d["vel_mps"])
        for v in ("default","tuned"):
            if name.startswith("inside"):
                a=inside["forward" if name=="inside_forward" else "offline"][v]
                add(name,"PF",v,a["scans"],a["frames"],a["target_pct"],a["position_m"],a["velocity_mps"])
            else:
                a=get_gap(selected_gap["bits"] if v=="tuned" else "orbit-n4096-a0.05-r1","post")
                add(name,"PF",v,int(a["scans"]),int(a["held"]),a["all_target_pct"],a["pos_m"],a["vel_mps"])
        if name=="after_return":
            raw=document("carrier-pf/summary.json")
            for v,c in (("tuned",raw["winner"]),("default",["orbit",1.,1.])):
                d=next(row for row in raw["confirmation"] if row["config"]==c)
                add(name,"Carrier PF",v,d["scans"],d["frames"],d["sign_pct"],d["pos_m"],d["vel_mps"])
    with (ROOT/"confirmation-comparison.csv").open("w") as f:
        w=csv.DictWriter(f,fieldnames=all_rows[0]); w.writeheader(); w.writerows(all_rows)
    phases = ["inside_forward","inside_complete","after_return"]
    fig,axes=plt.subplots(1,3,figsize=(12,4.1),sharey=True)
    fig.subplots_adjust(top=.77,left=.08,right=.99,bottom=.16,wspace=.1)
    fig.suptitle("Which tuning gains carried over to reserved rooftop scans?",fontsize=16,weight="bold",y=.98)
    fig.text(.5,.86,"Each pair compares the previous and selected settings on the same randomly held frames.",
             fontsize=10.5,ha="center")
    palette={"PF":"#a7551b","EKF":"#3c6087","Carrier PF":"#694071"}
    for ax,phase,title in zip(axes,phases,("During a clip · 6 scans","Completed clip · 6 scans","Signal returns · 17 scans"),strict=True):
        sub=[r for r in all_rows if r["phase"]==phase]
        batch=next(r["qualified_sign_agreement_percent"] for r in sub if r["method"]=="FULLSAMP07")
        ax.axhline(batch,ls="--",color="#216d55",lw=1.5)
        ax.text(.04,batch+.22,f"FULLSAMP07  {batch:.2f}%",color="#165c46",fontsize=9)
        for i,m in enumerate(("PF","EKF","Carrier PF")):
            pair={r["configuration"]:r["qualified_sign_agreement_percent"] for r in sub if r["method"]==m}
            if not pair:
                continue
            x0,x1=i-.19,i+.19
            ax.plot([x0,x1],[pair["default"],pair["tuned"]],c=palette[m],lw=2)
            ax.scatter(x0,pair["default"],facecolors="white",edgecolors=palette[m],s=40,zorder=5)
            ax.scatter(x1,pair["tuned"],c=palette[m],s=40,zorder=5)
            ax.annotate(f'{pair["tuned"]:.2f}',(x1,pair["tuned"]),textcoords="offset points",xytext=(0,-14),ha="center",fontsize=8.5)
        labels=["PF","EKF"]+(["Carrier PF"] if phase=="after_return" else [])
        ax.set(xticks=range(len(labels)),xticklabels=labels,xlim=(-.48,len(labels)-.49),title=title)
        ax.grid(axis="y",alpha=.18)
        ax.spines[["top","right"]].set_visible(False)
    axes[0].set_ylabel("Qualified XYZ signs matched (%)")
    limits=axes[0].get_ylim()
    axes[0].set_ylim(limits[0]-1,limits[1]+.7)
    fig.text(.5,.025,"Open circle = previous setting     Filled circle = development-selected setting",
             fontsize=9.5,ha="center")
    fig.savefig(ROOT/"confirmation-sweep.png",dpi=170)
    plt.close(fig)
    print(json.dumps(all_rows,indent=1))


if __name__=="__main__":
    run()
