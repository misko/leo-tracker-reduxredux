"""Select each EKF on development rows and grade that same fixed rule on untouched groups."""
from collections import defaultdict
import csv
import json
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parent
MATCHED=ROOT.parents[1]/"20261206-matched-filter-comparison"


def read(p):
    with p.open() as f: return list(csv.DictReader(f))


def save(p, data):
    with p.open("w") as f:
        table=csv.DictWriter(f,fieldnames=data[0]);table.writeheader();table.writerows(data)


def summarise(data):
    rates=np.array([100*sum(int(r[f"hit{i}"]) for r in data)/sum(int(r[f"den{i}"]) for r in data) for i in range(4)])
    return dict(scans=len(data),frames=sum(int(r["frames"]) for r in data),
                qualified=sum(int(r["den0"]) for r in data),agreement_pct=float(rates[0]),wrong_pct=float(rates[1:].mean()),
                adjusted_pp=float(rates[0]-rates[1:].mean()),pos_m=float(np.median([float(r["pos_m"]) for r in data])),
                vel_mps=float(np.median([float(r["vel_mps"]) for r in data])),
                rf_pos_m=float(np.median([float(r["rf_pos_m"]) for r in data])) if data[0]["rf_pos_m"] else None,
                rf_vel_mps=float(np.median([float(r["rf_vel_mps"]) for r in data])) if data[0]["rf_vel_mps"] else None)


def load_baselines():
    output=[]
    for f,phases in [("inside",{"fullsamp07_prior_quarters":"inside_forward","fullsamp07":"inside_complete"}),
                      ("between-reference",{"coast_fullsamp07":"gap","coast_gravity":"gap","post_fullsamp07":"after_return"})]:
        for src in read(MATCHED/f/"per-scan.csv"):
            model=src["method"]
            if model not in phases: continue
            phase=phases[model]
            within=f=="inside"
            output.append(dict(config=("unfiltered_gravity" if model=="coast_gravity" else "FULLSAMP07"),
                            phase=phase,recording=src["recording"],clock=src.get("clock",""),frames=src["frames"],
                            pos_m=src["position_m" if within else "pos_m"],vel_mps=src["velocity_mps" if within else "vel_mps"],
                            rf_pos_m=src.get("rf_mid_position_m","") if phase=="gap" else "",
                            rf_vel_mps=src.get("rf_mid_velocity_mps","") if phase=="gap" else "",
                            **{f"hit{i}":src[f"hit{i}_0" if within else f"all_hits{i}"] for i in range(4)},
                            **{f"den{i}":src[f"qualified{i}_0" if within else f"all_total{i}"] for i in range(4)},
                            accepted="",rejected=""))
    return output


def main():
    trial=read(ROOT/"inside.csv")+read(ROOT/"between.csv")
    save(ROOT/"per-scan.csv",trial)
    trial+=load_baselines()
    split={(r["recording"],role):r for r in read(ROOT.parent/"partition.csv") for role in r["roles"].split(",")}
    configs=[r["config"] for r in read(ROOT/"configs.csv")]
    indexed=defaultdict(list)
    for r in trial:
        role="inside" if r["phase"].startswith("inside_") else "between"
        part=split[r["recording"],role]
        indexed[r["phase"],r["config"],part["split"]].append(r)
    allstats={k:summarise(v) for k,v in indexed.items()}
    broad=[dict(phase=k[0],config=k[1],split=k[2],**v) for k,v in allstats.items()]
    save(ROOT/"group-results.csv",broad)
    report={}
    for phase in ("inside_forward","inside_complete","gap","after_return"):
        def rank(c):
            s=allstats[phase,c,"development"]
            return s["rf_vel_mps"] if phase=="gap" else -s["adjusted_pp"]
        selected=min(configs,key=rank)
        opts=dict(selected=selected,default=configs[0],constant_velocity=configs[-1],FULLSAMP07="FULLSAMP07")
        if phase=="gap":
            opts["gravity_only"]="unfiltered_gravity"
        report[phase]=dict(selected=selected)
        for label,c in opts.items():
            report[phase][label+"_scores"]={s:allstats[phase,c,s] for s in ("development","confirmation")}
        left={r["recording"]:r for r in indexed[phase,selected,"confirmation"]}
        right={r["recording"]:r for r in indexed[phase,configs[0],"confirmation"]}
        assert left.keys()==right.keys()
        group=defaultdict(list)
        for k in left:group[split[k,"inside" if phase.startswith("inside_") else "between"]["group"]].append(k)
        rng=np.random.default_rng(71233)
        names=list(group)
        seq=[[r for g in draw for r in group[g]] for draw in rng.choice(names,(3000,len(names)),replace=True)]
        ids=sorted(left)
        idx={k:i for i,k in enumerate(ids)}
        def metrics(table):
            counts=np.array([[int(table[k][f"hit{j}"]) for j in range(4)] for k in ids]); den=np.array([[int(table[k][f"den{j}"]) for j in range(4)] for k in ids])
            pos=np.array([float(table[k]["pos_m"]) for k in ids]); vel=np.array([float(table[k]["vel_mps"]) for k in ids])
            out=[]
            for draw in seq:
                s=[idx[k] for k in draw]
                rates=100*counts[s].sum(0)/den[s].sum(0)
                out.append((rates[0],rates[0]-rates[1:].mean(),np.median(pos[s]),np.median(vel[s])))
            return np.array(out)
        ci=np.percentile(metrics(left)-metrics(right),[2.5,97.5],axis=0)
        report[phase]["confirmation_selection_minus_default_95"]=dict(zip(("target_pp","adjusted_pp","position_m","velocity_mps"),ci.T.tolist()))
    (ROOT/"summary.json").write_text(json.dumps(report,indent=2)+"\n")
    for phase,p in report.items():
        print(phase,p["selected"])
        for m in ("default","selected","constant_velocity","FULLSAMP07"):
            x=p[m+"_scores"]["confirmation"]
            print(m,*(round(x[k],4) for k in ("agreement_pct","adjusted_pp","pos_m","vel_mps")),x["rf_vel_mps"])


if __name__=="__main__":
    main()
