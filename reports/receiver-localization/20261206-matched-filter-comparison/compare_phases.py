"""Put streaming, completed-clip, between-clip and return-to-signal scores on matched rows."""
import csv
import json
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
import numpy as np

ROOT = Path(__file__).resolve().parent
SHORT = "FULLSAMP07"
PF = "Particle filter"
EKF = "Extended Kalman"
GRAVITY = "Gravity-only"
COLORS = {SHORT:"#13546a",PF:"#b45d19",EKF:"#805286",GRAVITY:"#168069"}


def rows(file):
    with file.open() as f:
        return list(csv.DictReader(f))


def export(file, data):
    with file.open("w") as f:
        w=csv.DictWriter(f,fieldnames=data[0])
        w.writeheader()
        w.writerows(data)


def run():
    inside = rows(ROOT/"inside/per-scan.csv")
    between = rows(ROOT/"between-reference/per-scan.csv")
    particles = rows(ROOT/"between/scans.csv")
    held = json.loads((ROOT/"between-reference/held-rows.json").read_bytes())
    rkeys = {(r["recording"],int(r["clock"]),int(slot)) for r in held for slot in r["slots"]}
    pkeys = {(r["recording"],int(r["clock"]),int(r["slot"])) for r in rows(ROOT/"between/held-rows.csv")}
    assert pkeys == rkeys and len(rkeys)==23_047
    bins = defaultdict(list)
    for phase,methods in (
        ("Inside, forward",{SHORT:"fullsamp07_prior_quarters",PF:"pf_forward",EKF:"ekf_prior"}),
        ("Inside, completed",{SHORT:"fullsamp07",PF:"pf_smooth",EKF:"rts"})
    ):
        for label,method in methods.items():
            for r in inside:
                if r["method"]==method:
                    bins[phase,label].append((r["recording"],int(r["frames"]),int(r["hit0_0"]),int(r["qualified0_0"]),
                        float(r["position_m"]),float(r["velocity_mps"]),float("nan"),float("nan")))
    for phase,methods in (
        ("Across gap",{SHORT:"coast_fullsamp07",GRAVITY:"coast_gravity",EKF:"coast_ekf",PF:"pre"}),
        ("After return",{SHORT:"post_fullsamp07",EKF:"post_ekf",PF:"post"})
    ):
        for label,method in methods.items():
            if label==PF:
                for r in particles:
                    if r["method"]=="state_pf" and r["phase"]==method:
                        bins[phase,label].append((r["recording"],int(r["held"]),int(r["all0_hits"]),int(r["all0_qualified"]),
                            float(r["pos_m"]),float(r["vel_mps"]),float(r["rf_mid_pos_m"]),float(r["rf_mid_vel_mps"])))
            else:
                for r in between:
                    if r["method"]==method:
                        bins[phase,label].append((r["recording"],int(r["frames"]),int(r["all_hits0"]),int(r["all_total0"]),
                            float(r["pos_m"]),float(r["vel_mps"]),float(r["rf_mid_position_m"]),float(r["rf_mid_velocity_mps"])))
    brief=[]; recorded=[]
    for (phase,label),data in bins.items():
        assert len(data)==(16 if phase.startswith("Inside") else 50)
        assert sorted((r[0],r[1],r[3]) for r in data)==sorted((r[0],r[1],r[3]) for r in bins[phase,SHORT])
        xyz=np.array([r[4:] for r in data])
        brief.append(dict(phase=phase,method=label,n_scans=len(data),held_frames=sum(r[1] for r in data),
                          held_signs=sum(r[3] for r in data),
                          sign_agreement_pct=100*sum(r[2] for r in data)/sum(r[3] for r in data),
                          median_3d_pos_vs_tle_m=np.median(xyz[:,0]),median_3d_vel_vs_tle_mps=np.median(xyz[:,1]),
                          next_rf_pos_m=np.median(xyz[:,2]) if phase=="Across gap" else "",
                          next_rf_vel_mps=np.median(xyz[:,3]) if phase=="Across gap" else ""))
        for rec,frames,h,d,p,v,rp,rv in data:
            recorded.append(dict(phase=phase,method=label,recording=rec,frames=frames,hits=h,qualified=d,
                                 position_m=p,velocity_mps=v,rf_gap_position_m=rp if phase=="Across gap" else "",
                                 rf_gap_velocity_mps=rv if phase=="Across gap" else ""))
    export(ROOT/"phase-summary.csv",brief)
    export(ROOT/"phase-by-scan.csv",recorded)
    fig,axes=plt.subplots(2,2,figsize=(10.6,7.2))
    fig.subplots_adjust(left=.075,right=.98,top=.86,bottom=.13,wspace=.22,hspace=.5)
    fig.suptitle("How the three estimators compare on matched rooftop scans",size=17,weight="bold",y=.98)
    fig.text(.5,.908,"Dots mark scan medians. The FULLSAMP07 gap curve extrapolates its last fitted acceleration.",
             ha="center",fontsize=10.5)
    titles=("While the one-second clip arrives","After the complete clip is available",
            "Forecast across the gap to the next sighting","After the next sighting is processed")
    for ax,phase,title in zip(axes.ravel(),("Inside, forward","Inside, completed","Across gap","After return"),titles,strict=True):
        for label in (SHORT,PF,EKF,GRAVITY):
            if (phase,label) not in bins:
                continue
            data=bins[phase,label]
            coast=phase=="Across gap"
            x=np.sort([r[7] if coast else 100*r[2]/r[3] for r in data])
            y=100*np.arange(1,len(x)+1)/len(x)
            ax.step(x,y,where="post",color=COLORS[label],lw=1.9,label=label,ls="--" if label==GRAVITY else "-")
            ax.scatter(np.median(x),50,color=COLORS[label],s=29,zorder=4,edgecolors="white",linewidths=.5)
        ax.set_title(title,fontsize=12,loc="left",weight="bold")
        ax.set(ylim=(0,103),yticks=[0,25,50,75,100])
        ax.grid(alpha=.18)
        ax.spines[["top","right"]].set_visible(False)
        if phase=="Across gap":
            ax.set_xscale("log")
            ax.set_xlabel("3D velocity difference from next RF fit (m/s, log scale)")
            ax.xaxis.set_major_formatter(FuncFormatter(lambda v,_:f"{v:g}"))
        else:
            ax.set_xlabel("Qualified XYZ signs matched (%)")
    for ax in axes[:,0]:
        ax.set_ylabel("Cumulative share of scans (%)")
    h,l=axes[1,0].get_legend_handles_labels()
    fig.legend(h,l,loc="lower center",bbox_to_anchor=(.5,.005),ncol=4,frameon=False)
    fig.savefig(ROOT/"comparison-by-scan.png",dpi=165)
    plt.close(fig)
    print(*brief,sep="\n")


if __name__=="__main__":
    run()
