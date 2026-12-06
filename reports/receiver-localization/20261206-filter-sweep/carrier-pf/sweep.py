"""Sweep powers of carrier evidence and inherited weights in the no-birth gap particle filter."""
import csv
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.special import softmax

OUT = Path(__file__).resolve().parent
ROOT = OUT.parent
BASE = ROOT.parent/"20261206-matched-filter-comparison/between"
sys.path.insert(0,str(BASE))
import particle as pf

DEFAULT = ("orbit",1.,1.)
GRID = [DEFAULT] + [("orbit", a,b) for a in (0.,.25,1.,2.,4.) for b in (.25,.5,1.) if (a,b)!=(1.,1.)]
CONTROLS = [("linear",1.,1.),("quadratic",1.,1.)]


def votes_and_count(state,t,weights,observed,ok):
    cloud=pf.to9(state)
    counts=np.zeros((len(weights),4),dtype="i8")
    for begin in range(0,len(t),16):
        sl=slice(begin,begin+16)
        p,_=pf.data.vector_trajectory(cloud,t[sl])
        signs=((p.view("<u8")[...,None]>>pf.BITS)&1).astype("f8")
        votes=np.einsum("wp,pfab->wfab",weights,signs,optimize=False)>=.5
        counts+=((votes[:,:,None]==observed[None,sl]) & ok[None,sl]).sum((1,3,4))
    return counts


def training_score(state, train_t, obs):
    native=pf.to9(state)
    score=np.zeros(len(native))
    for begin in range(0,len(train_t),24):
        sl=slice(begin,begin+24)
        positions,_=pf.data.vector_trajectory(native,train_t[sl])
        bits=((positions.view("<u8")[...,None]>>pf.BITS[16:43])&1).astype("f8")
        evidence=np.einsum("ptab,tab->pt",1-2*bits,obs[sl],optimize=False)
        den=np.abs(obs[sl]).sum(axis=(1,2))
        score+=(2*evidence/np.maximum(den,1e-12)).sum(1)
    return score


def track(state,t,model):
    if model=="orbit":
        return pf.advance(state,t)
    a=pf.acc(state[:,:3],state[:,3:]) if model=="quadratic" else np.zeros_like(state[:,:3])
    return np.c_[state[:,:3]+t*state[:,3:]+.5*t*t*a,state[:,3:]+t*a]


def eval_split(part, configs):
    roster={(r["recording"],r["clock"]):r for r in pf.data.load_table(pf.data.ARCHIVE/"roster.csv")}
    reference={(r["recording"],r["clock"]):r for r in pf.data.load_table(pf.data.CAUSAL/"coverage.csv")}
    partition={(r["recording"],r["clock"]):r["split"] for r in pf.data.load_table(ROOT/"partition.csv")}
    prev={}; out=[]
    group=defaultdict(list)
    for l in pf.data.load_table(pf.STUDY/"hybrid/folds.csv"):
        key=(l["recording"],l["clock"])
        assert partition[key]==partition[l["prior_rec"],l["prior_clock"]]
        if partition[key]==part:
            group[key].append(l)
    for key in sorted(group,key=lambda k:int(reference[k]["midpoint_utc_ns"])):
        r=roster[key]
        truth={int(a["counter8"]):a for a in pf.data.load_table(pf.data.CAUSAL/"parts"/(Path(r["name"]).stem+".csv"))}
        rf_counts=defaultdict(lambda:np.zeros(4,dtype=int))
        qtot=np.zeros(4,dtype=int);frames=0; err=defaultdict(list); coast=defaultdict(list)
        with np.load(pf.data.ARCHIVE/"clocks"/r["name"]) as z, np.load(r["native_path"]) as left, np.load(r["rf_path"]) as right:
            for col in ("time_s","counter8","slot","fold"):
                np.testing.assert_array_equal(z[col], left[col]); np.testing.assert_array_equal(z[col],right[col])
            lrf,rrf=left["soft"][:,0],right["sss_bounded"]
            for link in group[key]:
                f=int(link["fold"]);source=(link["prior_rec"],link["prior_clock"])
                dt=(int(reference[key]["midpoint_utc_ns"])-int(reference[source]["midpoint_utc_ns"]))*1e-9
                mask=z["clean"] & (z["fold"]==f) & np.isin(z["counter8"],list(truth))
                assert mask.sum()==int(link["frames"])
                sign=lrf[mask]<0
                ok=(sign==(rrf[mask]<0)) & (abs(lrf[mask])>=.55) & (abs(rrf[mask])>=.55)
                qtot+=ok.sum((0,2,3)); frames+=int(mask.sum())
                t=z["time_s"][mask]-.5
                catalog=np.array([[float(truth[int(idx)][k]) for k in [*[f"truth_{a}_m" for a in "xyz"],*[f"truth_v{a}_mps" for a in "xyz"]]] for idx in z["counter8"][mask]])
                train_t,train_obs=pf.observations(z,lrf,rrf,f)
                with np.load(pf.data.ARCHIVE/"clocks"/roster[source]["name"]) as bank:
                    initial,pw=pf.initial(bank,f,"carrier_pf",source,None)
                for dyn in sorted({c[0] for c in configs}):
                    choices=[c for c in configs if c[0]==dyn]
                    incoming,priors=prev.get((source,f,dyn),(initial,{c:pw for c in choices}))
                    predicted=track(incoming,dt,dyn)
                    evidence=training_score(predicted,train_t,train_obs)
                    weights=[]
                    for c in choices:
                        w=priors[c]
                        best_pre=predicted[np.argmax(w)]
                        d=(best_pre-z["states"][4,f,:2].ravel()).reshape(2,3)
                        coast[c].append(np.linalg.norm(d,axis=1))
                        w=softmax(c[2]*np.log(np.maximum(w,1e-300))+c[1]*evidence)
                        weights.append(w)
                        best=pf.to9(predicted[[np.argmax(w)]])[0]
                        err[c].append(pf.score_state(best,t,catalog))
                    hits=votes_and_count(predicted,t,np.stack(weights),sign,ok)
                    for c,h in zip(choices,hits,strict=True):
                        rf_counts[c]+=h
                    prev[key,f,dyn]=predicted,dict(zip(choices,weights,strict=True))
        for c in configs:
            errors=np.median(np.concatenate(err[c]),axis=0)
            continuity=np.median(coast[c],axis=0)
            out.append(dict(recording=key[0],split=part,dynamics=c[0],likelihood=c[1],prior=c[2],
                frames=frames,pos_m=errors[0],vel_mps=errors[1],pre_pos_m=continuity[0],pre_vel_mps=continuity[1],
                **{f"hit{i}":h for i,h in enumerate(rf_counts[c])},**{f"den{i}":d for i,d in enumerate(qtot)}))
    return out


def summarize(rows,configs):
    result=[]
    for c in configs:
        subset=[r for r in rows if (r["dynamics"],r["likelihood"],r["prior"])==c]
        hit=np.array([[r[f"hit{i}"] for i in range(4)] for r in subset]).sum(0)
        den=np.array([[r[f"den{i}"] for i in range(4)] for r in subset]).sum(0)
        rates=100*hit/den
        result.append(dict(config=c,sign_pct=rates[0],control_adjusted_pp=rates[0]-rates[1:].mean(),
                           frames=sum(r["frames"] for r in subset),scans=len(subset),
                           **{k:np.median([r[k] for r in subset]) for k in ("pos_m","vel_mps","pre_pos_m","pre_vel_mps")}))
    return result


def main():
    development=eval_split("development",GRID+CONTROLS)
    ds=summarize(development,GRID+CONTROLS)
    winner=max(ds[:len(GRID)],key=lambda r:r["control_adjusted_pp"])["config"]
    (OUT/"locked.json").write_text(json.dumps(dict(winner=winner,development=ds),indent=2)+"\n")
    configs=list(dict.fromkeys([winner,DEFAULT,*CONTROLS]))
    confirmation=eval_split("confirmation",configs)
    out=development+confirmation
    pf.data.save_table(OUT/"per-scan.csv",out)
    archived={r["recording"]:r for r in pf.data.load_table(BASE/"scans.csv") if r["method"]=="carrier_pf" and r["phase"]=="post"}
    for r in out:
        if (r["dynamics"],r["likelihood"],r["prior"])==DEFAULT:
            base=archived[r["recording"]]
            for i in range(4):
                assert r[f"den{i}"]==int(base[f"all{i}_qualified"]) and r[f"hit{i}"]==int(base[f"all{i}_hits"]),r
            np.testing.assert_allclose([r["pos_m"],r["vel_mps"]],[float(base["pos_m"]),float(base["vel_mps"])],rtol=0,atol=1e-9)
    summary=dict(winner=winner,development=ds,confirmation=summarize(confirmation,configs))
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary["confirmation"],indent=1),flush=True)


if __name__=="__main__":
    main()
