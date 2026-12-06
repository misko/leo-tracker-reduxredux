"""Predict agreement with a qualified held RF sign on matched completed clips."""
import csv
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
from scipy.special import softmax

OUT = Path(__file__).resolve().parent
SWEEP = OUT.parents[1] / "20261206-filter-sweep"


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ekf = module("previous_ekf", SWEEP / "ekf/sweep.py")
sys.modules.pop("run")
pf = module("previous_pf", SWEEP / "inside-pf/sweep.py")
QUAL = 0.55
BANDS = ((0,16),(16,28),(28,43),(43,52),(52,63),(63,64))
BAND_INDEX = np.repeat(np.arange(len(BANDS)), [b-a for a,b in BANDS])
PF_ARMS = ("PF", "PF-weighted-middle", "PF-all", "PF-weighted-all")
FRESH_PF = "PF-full-training-refresh"
POINT_ARMS = ("FULLSAMP07","EKF")
TUNED = ekf.Settings(*ekf.BASE, inflation=16)
sys.path.insert(0, str(OUT.parent / "pf"))
late_pf = module("late_pf_uncertainty", OUT.parent / "pf/run.py")


def matched(row):
    obs, soft, states = pf.local.load(row)
    with np.load(pf.MATCH / "outputs" / row["name"]) as z:
        ix = np.searchsorted(obs["slot"], z["slot"])
        for key in ("slot","fold","counter8"):
            np.testing.assert_array_equal(obs[key][ix], z[key])
    return obs, soft, states, ix


def labels(soft):
    a,b = soft[:,0],soft[:,1]
    return a < 0, ((a < 0)==(b < 0)) & (abs(a)>=QUAL) & (abs(b)>=QUAL)


def point_signs(row, obs, states, ix):
    times = obs["time_s"][ix]
    folds = obs["fold"][ix]
    blocks = (4*times).astype(int)
    predictions = {m:np.zeros((len(ix),3,64),bool) for m in POINT_ARMS}
    for f in range(4):
        held = folds==f
        state = ekf.inside.orbit(states[f].ravel(), times[held]-.5)
        predictions["FULLSAMP07"][held] = pf.particle.bits_of(state[:,:3])
        path = ekf.WITHIN / "local" / (row["name"][:-4]+f"-f{f}.npz")
        with np.load(path) as z:
            _,smooth,_,_ = ekf.quarters(z["states"],TUNED)
        for b in np.unique(blocks[held]):
            use = held & (blocks==b)
            state = ekf.inside.orbit(smooth[b], times[use]-(b+.5)/4)
            predictions["EKF"][use] = pf.particle.bits_of(state[:,:3])
    return predictions


def pf_votes(row,obs,soft,ix,skill):
    times = obs["time_s"]
    votes = {m:np.zeros((len(ix),3,64),bool) for m in PF_ARMS}
    certainty = {m:np.zeros((len(ix),3,64)) for m in PF_ARMS}
    for f in range(4):
        train = np.flatnonzero(obs["clean"] & (obs["fold"]!=f))
        for n in (192,48):
            path = pf.OUT / "fits" / (row["name"][:-4]+f"-f{f}-n{n}.npz")
            if len(train)>=n and path.exists():
                with np.load(path) as z:
                    fit = dict(z)
                if fit["winner"]>=0:
                    break
        else:
            raise ValueError("Missing reference bank")
        mid = times[train[:n]].mean()
        states,prior = pf.bank(fit,mid,1,3)
        evidence = {m:[] for m in PF_ARMS}
        for j in range(n,len(train),24):
            group=train[j:j+24]
            p,_=pf.forecast(states,times[group],mid,"orbital")
            signs=1.-2*pf.particle.bits_of(p)
            observed=np.clip(soft[group,:,0].mean(1),-1,1)
            for m in PF_ARMS:
                cols = slice(None) if "all" in m else slice(16,43)
                val=observed[:,:,cols]
                if "weighted" in m:
                    val = val*skill[:,cols]
                raw=np.einsum("tnab,tab->tn",signs[:,:,:,cols],val)
                den=abs(val).sum((1,2))
                evidence[m].append(raw/np.where(den>0,den,1)[:,None])
        weights={}
        for m,rows in evidence.items():
            score=np.cumsum(np.concatenate(rows),axis=0)[-1] if rows else 0.
            weights[m]=softmax(np.log(np.maximum(prior,1e-300))+2*score)
        take=np.flatnonzero(obs["fold"][ix]==f)
        for j in range(0,len(take),24):
            group=take[j:j+24]
            p,_=pf.forecast(states,times[ix[group]],mid,"orbital")
            bits=pf.particle.bits_of(p)
            for m,w in weights.items():
                prob=np.einsum("n,tnab->tab",w,bits)
                votes[m][group]=np.where(abs(prob-.5)>1e-12,prob>.5,bits[:,np.argmax(w)])
                certainty[m][group]=np.maximum(prob,1-prob)
    return votes,certainty


def refreshed_votes(row,obs,ix,old_votes,old_conf):
    votes,confidence=old_votes.copy(),old_conf.copy()
    with np.load(row["clock_input"]) as archive:
        for f in range(4):
            fit=late_pf.full_fits(archive,f)
            if fit is None:
                continue
            train=obs["clean"] & (obs["fold"]!=f)
            mid=obs["time_s"][train].mean()
            states,w=pf.bank(fit,mid,1,3)
            w=softmax(np.log(np.maximum(w,1e-300)))
            ids=np.flatnonzero(obs["fold"][ix]==f)
            for j in range(0,len(ids),24):
                matched=ids[j:j+24]
                p,_=pf.forecast(states,obs["time_s"][ix[matched]],mid,"orbital")
                bits=pf.particle.bits_of(p)
                probability=np.einsum("n,tnab->tab",w,bits)
                votes[matched]=np.where(abs(probability-.5)>1e-12,probability>.5,bits[:,np.argmax(w)])
                confidence[matched]=np.maximum(probability,1-probability)
    return votes,confidence


def checked(row,method,hits):
    rec=row["recording"]
    if method=="FULLSAMP07":
        r=next(r for r in pf.local.read(pf.MATCH/"per-scan.csv") if r["recording"]==rec and r["method"]=="fullsamp07")
        cols=[f"hit{k}_0" for k in range(4)]
    elif method=="EKF":
        r=next(r for r in pf.local.read(ekf.OUT/"inside.csv") if r["recording"]==rec and r["config"]==TUNED.name and r["phase"]=="inside_complete")
        cols=[f"hit{k}" for k in range(4)]
    elif method==FRESH_PF:
        source=OUT.parent/"pf"/role_lookup()[rec]/(rec+".csv")
        r=next(r for r in pf.local.read(source) if r["phase"]=="offline" and r["arm"]=="1s_replace")
        cols=["hits",*[f"w{k}_hits" for k in (1,2,3)]]
    else:
        r=next(r for r in pf.local.read(pf.OUT/role_lookup()[rec]/(rec+".csv")) if r["phase"]=="offline" and r["setting"]=="prefix192-scale1-beta2-shell3-orbital")
        cols=["hits",*[f"w{k}_hits" for k in (1,2,3)]]
    np.testing.assert_array_equal(hits,[int(float(r[c])) for c in cols])


def role_lookup():
    return {r["recording"]:r["split"] for r in pf.local.read(SWEEP/"partition.csv") if "inside" in r["roles"]}


def groups(pred,confidence,observed,q):
    indices = np.minimum(4, np.maximum(0, np.floor((confidence-.5)*10).astype(int)))
    group = BAND_INDEX[None,None,:]*5+indices
    matched=(pred==observed)[q]
    binc=lambda w:np.bincount(group[q],weights=w,minlength=len(BANDS)*5).reshape(len(BANDS),5)
    error=1-matched.astype(float)
    native=(confidence[q]-(1-error))**2
    return np.stack((binc(None),binc(matched),binc(native)))


def evaluation(rows,role,skill):
    saved={}
    for row in rows:
        obs,soft,states,ix=matched(row)
        y,q=labels(soft[ix])
        point=point_signs(row,obs,states,ix)
        votes,conf=pf_votes(row,obs,soft,ix,skill)
        votes[FRESH_PF],conf[FRESH_PF]=refreshed_votes(row,obs,ix,votes["PF"],conf["PF"])
        for method,pred in (point|votes).items():
            hits=(q & (y==pred[:,None])).sum((0,2,3))
            if method in (*POINT_ARMS,"PF",FRESH_PF): checked(row,method,hits)
            stats=groups(pred,conf.get(method,np.ones_like(pred,float)),y[:,0],q[:,0])
            saved[row["recording"],method] = (stats,hits,q.sum((0,2,3)))
        print(role,row["recording"],flush=True)
    return saved


def carrier_skill(rows):
    qualify=np.zeros((4,3,64),int)
    hits=np.zeros_like(qualify)
    for row in rows:
        obs,soft,states,ix=matched(row)
        times=obs["time_s"][ix]; held=obs["fold"][ix]
        signs=np.zeros((len(ix),3,64),bool)
        for f in range(4):
            state=ekf.inside.orbit(states[f].ravel(),times[held==f]-.5)
            signs[held==f]=pf.particle.bits_of(state[:,:3])
        y,q=labels(soft[ix])
        qualify+=q.sum(0)
        hits+=(q&(y==signs[:,None])).sum(0)
    rates=(hits+5)/(qualify+10)
    weights=np.maximum(0,rates[0]-rates[1:].mean(0))
    np.savez(OUT/"carrier-weights.npz",weights=weights,hits=hits,qualified=qualify)
    return weights


def calibrations(train):
    den,hits,_=train
    global_mean=np.clip(hits.sum()/den.sum(),.5,1)
    by_band=np.clip((hits.sum(1)+100*global_mean)/(den.sum(1)+100),.5,1)[:,None]
    by_band_vote=np.clip((hits+100*by_band)/(den+100),.5,1)
    return dict(global_rate=np.full(den.shape,global_mean),band=np.broadcast_to(by_band,den.shape),
                band_and_vote=by_band_vote)


def store(rows,path):
    with path.open("w") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def main():
    split=role_lookup()
    roster=pf.local.read(pf.baseline.PREV/"kalman/roster.csv")
    development=[r for r in roster if split[r["recording"]]=="development"]
    confirmation=[r for r in roster if split[r["recording"]]=="confirmation"]
    skill=carrier_skill(development)
    dev=evaluation(development,"development",skill)
    conf=evaluation(confirmation,"confirmation",skill)
    detail=[]; output=[]; per_band=[]
    for m in (*POINT_ARMS,*PF_ARMS,FRESH_PF):
        train=np.sum([a for (_,method),(a,_,_) in dev.items() if method==m],axis=0)
        calib=calibrations(train)
        for (rec,method),(stats,hits,totals) in conf.items():
            if method!=m: continue
            n,h,raw = stats
            row=dict(recording=rec,method=m,qualified=int(n.sum()),correct=int(h.sum()),
                     **{f"correct_{i}":int(hits[i]) for i in range(4)},**{f"total_{i}":int(totals[i]) for i in range(4)})
            if m not in POINT_ARMS: row["native_brier"]=raw.sum()/n.sum()
            else: row["native_brier"]=None
            for k,c in calib.items():
                row[k]=((1-c)**2*h+c**2*(n-h)).sum()/n.sum()
            detail.append(row)
        test=np.sum([a for (_,method),(a,_,_) in conf.items() if method==m],axis=0)
        for b,(lo,hi) in enumerate(BANDS):
            n,h=test[:2,b].sum(1)
            develop_n,develop_h=train[:2,b].sum(1)
            per_band.append(dict(method=m,lsb=lo,msb=hi-1,n=int(n),observed=h/n,
                                 development=develop_h/develop_n))
        select=[r for r in detail if r["method"]==m]
        weight=np.array([r["qualified"] for r in select])
        out=dict(method=m,agreement=sum(r["correct"] for r in select)/weight.sum(),
                 **{k:np.average([r[k] for r in select],weights=weight) for k in calib},
                 native_brier=None if m in POINT_ARMS else np.average([r["native_brier"] for r in select],weights=weight))
        out["wrong_avg"]=np.mean([sum(r[f"correct_{i}"] for r in select)/sum(r[f"total_{i}"] for r in select) for i in (1,2,3)])
        output.append(out)
    store(output,OUT/"summary.csv");store(detail,OUT/"per-scan.csv");store(per_band,OUT/"per-band.csv")
    print(json.dumps(output,indent=2),flush=True)


if __name__=="__main__": main()
