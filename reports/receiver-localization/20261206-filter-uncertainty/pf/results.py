"""Select development settings and render the reserved scan comparison."""
import importlib.util
import json
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from fresh import OUT,local,baseline,sweep
spec = importlib.util.spec_from_file_location("uncertainty_particle_filters", OUT/"run.py")
particle_filters = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = particle_filters
spec.loader.exec_module(particle_filters)
ARMS = particle_filters.ARMS
import report as previous


def load(role):
    rows=[]
    for name in sorted(sweep.split_rows(role)):
        rows.extend(local.read(OUT/role/(name+".csv")))
    return rows


def summarize(rows):
    extended=[r | dict(refreshed_frames=0,mean_particles=0) for r in rows]
    d=previous.report(extended)
    for k in ("refreshed","mean_particles"):
        d.pop(k)
    for k in ("mid_forward","mid_offline","end_offline"):
        d[k]=int(sum(float(r.get(k,0)) for r in rows))
    return d


def bootstrap(rows,ref):
    ordered=lambda x:sorted(x,key=lambda t:t["recording"])
    rows,ref=ordered(rows),ordered(ref)
    assert [i["recording"] for i in rows]==[i["recording"] for i in ref]
    def matrix(r):
        return np.array([[float(t[k]) for k in ("low_hits","mid_hits","brier_sum","low_den","mid_den","den0")] for t in r])
    rng=np.random.default_rng(460701)
    take=rng.integers(len(rows),size=(4000,len(rows)))
    def metric(r):
        s=matrix(r)[take].sum(1)
        return np.column_stack((100*s[:,0]/s[:,3],100*s[:,1]/s[:,4],s[:,2]/s[:,5]))
    return previous.intervals(rows,ref) | dict(zip(("low_pp","mid_pp","brier"),np.quantile(metric(rows)-metric(ref),[.025,.975],axis=0).T.tolist()))


def metrics(role):
    data=load(role)
    packed={}
    for phase in sweep.PHASES:
        groups={name:[r for r in data if r["phase"]==phase and r["arm"]==name] for name in ARMS}
        reference=previous.fullsamp(role,phase)
        packed[phase]={}
        for name,rows in groups.items():
            if rows:
                vs_reference=bootstrap(rows,reference)
                vs_reference.pop("brier")
                packed[phase][name]=summarize(rows) | dict(
                    delta_vs_previous_ci=bootstrap(rows,groups["previous"]),
                    delta_vs_fullsamp07_ci=vs_reference)
        d=summarize(reference)
        d.pop("brier")
        packed[phase]["fullsamp07"]=d
    return packed


if __name__=="__main__":
    role=sys.argv[1]
    metrics_by_phase=metrics(role)
    dest=OUT/(role+"-summary.json")
    dest.write_text(json.dumps(metrics_by_phase,indent=2)+"\n")
    table=[]
    for phase,ls in metrics_by_phase.items():
        for name,v in ls.items():
            table.append(dict(phase=phase,arm=name,**{k:a for k,a in v.items() if not k.startswith("delta_vs_")}))
    baseline.save(OUT/(role+"-summary.csv"),table)
    if role=="development":
        selection={phase:max((name for name in arms if name!="fullsamp07"),key=lambda n:arms[n]["control_adjusted_pct"])
                    for phase,arms in metrics_by_phase.items()}
        (OUT/"selection.json").write_text(json.dumps(selection,indent=2)+"\n")
        print(selection)
    else:
        selected=json.loads((OUT/"selection.json").read_text())
        fig,axs=plt.subplots(1,2,figsize=(9.4,3.4),layout="constrained")
        for ax,(phase,arms) in zip(axs,metrics_by_phase.items(),strict=True):
            names=list(dict.fromkeys(("previous",selected[phase],"fullsamp07")))
            labels={"previous":"Earlier tuned PF","fullsamp07":"FULLSAMP07",selected[phase]:"Updated PF"}
            x=np.arange(len(names))
            for j,(field,label,color) in enumerate([("target_pct","All qualified signs","#277871"),("mid_pct","Bits 16–42","#355087"),("low_pct","Bits 0–15","#a55b15")]):
                y=[arms[name][field] for name in names]
                ax.plot(x,y,"-o",label=label,color=color)
            ax.set(title={"forward":"During the clip","offline":"Completed clip"}[phase],
                ylabel="RF sign agreement (%)",xticks=x,xticklabels=[labels[n] for n in names],ylim=(47,77))
            ax.tick_params(axis="x",labelrotation=9)
            ax.grid(axis="y",alpha=.2)
            ax.spines[["top","right"]].set_visible(False)
        axs[0].legend(frameon=False,fontsize=8)
        fig.suptitle("New particle trajectories on six reserved rooftop scans",weight="bold")
        fig.savefig(OUT/"particle-updates.png",dpi=150)
        for phase,name in selected.items():
            a=metrics_by_phase[phase][name]
            print(phase,name,a["target_pct"],a["low_pct"],a["mid_pct"],a["brier"],a["velocity_mps"],a["delta_vs_previous_ci"])
