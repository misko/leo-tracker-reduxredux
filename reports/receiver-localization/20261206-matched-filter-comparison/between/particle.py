"""Matched six-state and carrier-sign particle filtering across rooftop bursts."""
import csv
import hashlib
import json
import sys
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.special import ndtri, softmax
from scipy.stats import qmc

OUT=Path(__file__).resolve().parent
STUDY=OUT.parents[1]/"20261206-fullsamp07-orbit-filters"
sys.path.insert(0,str(STUDY/"particles"))
import particle_evaluation as data
sys.path.insert(0,str(STUDY/"kalman"))
import run as dynamics
sys.path.insert(0,str(OUT.parents[1]/"20261206-within-second-filters/particles"))
import evaluate as inside

FIELDS=("x","y","z","vx","vy","vz")
BANDS={"all":slice(None),"middle":slice(16,43),"low":slice(0,16)}
METHODS=("state_pf","state_pf_replica","carrier_pf")
FRAC=(.25,.5,.75,1.)
BITS=np.arange(64,dtype=np.uint64)


def seed(key):
    return int.from_bytes(hashlib.sha256(str(key).encode()).digest()[:4],"big")


def sobol(n_dim,key):
    u=qmc.Sobol(n_dim,scramble=True,seed=seed(key)).random_base2(11)
    x=ndtri(u)
    return np.r_[x,-x]


def acc(p,v):
    radius=np.linalg.norm(p,axis=1,keepdims=True)
    z2=np.square(p[:,2:3]/radius)
    j2=1.5*dynamics.J2*np.square(dynamics.EARTH_R/radius)*(5*z2-[1.,1.,3.])
    return dynamics.MU/radius**3*p*(j2-1) + 2*v@dynamics.ROT + -p@(dynamics.ROT@dynamics.ROT)


def derivative(x):
    return np.c_[x[:,3:],acc(x[:,:3],x[:,3:])]


def advance(x,dt):
    out=x.copy()
    n=max(1,int(np.ceil(dt/5))); step=dt/n
    for _ in range(n):
        a=derivative(out)
        b=derivative(out+a*step*.5)
        c=derivative(out+b*step*.5)
        d=derivative(out+c*step)
        out+=step/6*(a+2*(b+c)+d)
    return out


def weighted(x,w):
    return x[0]+w@(x-x[0])


def to9(x):
    return np.stack((x[:,:3],x[:,3:],acc(x[:,:3],x[:,3:])),axis=1)


def state_fields(x,prefix=""):
    return {prefix+n:float(value) for n,value in zip(FIELDS,x,strict=True)}


def initial(source,fold,method,key,noise):
    if method.startswith("state"):
        m=source["states"][4,fold,:2].ravel()
        x=m+sobol(6,(key,fold,method,"initial"))@np.linalg.cholesky(noise).T
        return x,np.ones(len(x))/len(x)
    bank={"eligible":source["eligible"][fold],"raw_scores":source["raw_scores"][fold],
          "states":source["states"][[6,7,8,1,9,10,11],fold]}
    particles,w,_=inside.particles(bank,.5)
    return particles[:,:2].reshape(-1,6),w


def predict(x,w,dt,method,key):
    if method=="carrier_pf":
        return advance(x,dt),{}
    normals=sobol(3,(key,method,"acceleration"))*.05
    rng=np.random.default_rng(seed((key,method,"process-permutation")))
    normals=normals[rng.permutation(len(normals))]
    path={}; central=x
    for f in FRAC:
        central=advance(central,.25*dt)
        t=f*dt
        cloud=central+np.c_[.5*t*t*normals,t*normals]
        path[f]=weighted(cloud,w)
    return cloud,path


def observations(z,first,second,fold):
    train=z["clean"] & (z["fold"]!=fold)
    values=np.clip((first[train,0,:,16:43]+second[train,0,:,16:43])*.5,-1,1)
    return z["time_s"][train]-.5, values


def carrier_weights(x,w,train_time,soft):
    native=to9(x);score=np.zeros(len(x))
    for k in range(0,len(train_time),24):
        times=train_time[k:k+24]
        obs=soft[k:k+24]
        pp,_=data.vector_trajectory(native,times)
        signs=((pp.view("<u8")[...,None]>>BITS[16:43]) & 1).astype(float)
        evidence=np.einsum("ptab,tab->pt",1-2*signs,obs,optimize=False)
        den=np.abs(obs).sum(axis=(1,2))
        score+=(2*evidence/np.maximum(den,1.e-12)).sum(1)
    return softmax(np.log(np.maximum(w,1.e-300))+score)


def resample(x,w,key):
    if 1/(w@w)>=len(w)/2:
        return x,w
    rng=np.random.default_rng(seed((key,"resample")))
    indices=np.searchsorted(np.cumsum(w),(rng.uniform()+np.arange(len(w)))/len(w))
    return x[np.minimum(indices,len(w)-1)],np.ones(len(w))/len(w)


def trajectories(state,t):
    return data.vector_trajectory(np.asarray(state).reshape(1,3,3),t)


def score_state(state,t,ref):
    p,v=trajectories(state,t)
    return np.column_stack((np.linalg.norm(p[0]-ref[:,:3],axis=1),np.linalg.norm(v[0]-ref[:,3:],axis=1)))


def sign_counts(sig,obs,ok):
    hit=(sig[:,None]==obs)&ok
    return {(band,j):(int(hit[:,j,:,s].sum()),int(ok[:,j,:,s].sum()))
            for band,s in BANDS.items() for j in range(4)}


def readouts(state,t,cloud=None,w=None):
    if cloud is None:
        p,_=trajectories(state,t)
        return ((p[0].view("<u8")[...,None]>>BITS)&1).astype(bool)
    native=to9(cloud)
    signs=[]
    for k in range(0,len(t),12):
        p,_=data.vector_trajectory(native,t[k:k+12])
        b=((p.view("<u8")[...,None]>>BITS)&1).astype(float)
        votes=np.einsum("p,pfab->fab",w,b,optimize=False)
        signs.append(votes>=.5)
    return np.concatenate(signs)


def noise(record,state):
    sigma=(int(record["hi_utc_ns"])-int(record["lo_utc_ns"]))*0.5e-9/np.sqrt(3)
    return dynamics.noise(state,sigma)


def study():
    roster={(r["recording"],r["clock"]):r for r in data.load_table(data.ARCHIVE/"roster.csv")}
    cov={(r["recording"],r["clock"]):r for r in data.load_table(data.CAUSAL/"coverage.csv") if int(r["paired"])}
    links=data.load_table(STUDY/"hybrid/folds.csv")
    def idkey(d): return (d["recording"],d["clock"])
    groups=defaultdict(list)
    for l in links: groups[idkey(l)].append(l)
    bytime=sorted(groups,key=lambda k:int(cov[k]["midpoint_utc_ns"]))
    state_rows=[];gap_rows=[];scans=[];row_scores=[];held_keys=[];memory={}
    for key in bytime:
        r=roster[key]; name=r["name"]
        ref_rows=data.load_table(data.CAUSAL/"parts"/(Path(name).stem+".csv"))
        ref={int(f["counter8"]):f for f in ref_rows}
        agg=defaultdict(list); mid=defaultdict(list); counts=defaultdict(lambda:defaultdict(lambda:np.zeros(2,dtype="i8")))
        with np.load(data.ARCHIVE/"clocks"/name) as file,np.load(r["native_path"]) as rf1,np.load(r["rf_path"]) as rf2:
            z={k:file[k] for k in ("time_s","slot","counter8","fold","clean","states")}
            assert str(file["native_sha"])==r["native_sha"]==data.sha(Path(r["native_path"]))
            assert str(file["rf_sha"])==r["rf_sha"]==data.sha(Path(r["rf_path"]))
            for k in ("time_s","slot","counter8","fold"):
                np.testing.assert_equal(z[k],rf1[k]);np.testing.assert_equal(z[k],rf2[k])
            left=rf1["soft"][:,0];right=rf2["sss_bounded"]
        for link in groups[key]:
            fold=int(link["fold"]);pid=(link["prior_rec"],link["prior_clock"])
            delta=(int(cov[key]["midpoint_utc_ns"])-int(cov[pid]["midpoint_utc_ns"]))*1e-9
            ids=np.flatnonzero(z["clean"] & (z["fold"]==fold) & np.isin(z["counter8"],list(ref)))
            assert len(ids)==int(link["frames"])
            held_keys.extend((key[0],key[1],fold,int(z["slot"][i]),int(z["counter8"][i])) for i in ids)
            for i in ids:
                rr=ref[int(z["counter8"][i])]
                assert int(rr["slot"])==int(z["slot"][i]) and float(rr["time_s"])==z["time_s"][i]
            t=z["time_s"][ids]-.5
            truth=np.array([[float(ref[int(i)][col]) for col in ([f"truth_{a}_m" for a in "xyz"]+[f"truth_v{a}_mps" for a in "xyz"])] for i in z["counter8"][ids]])
            target=z["states"][4,fold]
            target6=target[:2].ravel()
            released_slot=score_state(target,t,truth)
            np.testing.assert_allclose(released_slot,[[float(ref[int(i)][col]) for col in ("pos7_m","vel7_mps")] for i in z["counter8"][ids]],atol=3e-8,rtol=0)
            obs=left[ids]<0
            ok=((right[ids]<0)==obs)&(np.abs(left[ids])>=.55)&(np.abs(right[ids])>=.55)
            def record(method,phase,state,cloud=None,w=None):
                idx=(method,phase)
                ag=score_state(state,t,truth)
                agg[idx].append(ag)
                mid[idx].append(np.linalg.norm((state[:2].ravel()-target6).reshape(2,3),axis=1))
                ct=sign_counts(readouts(state,t,cloud,w),obs,ok)
                for var,n in ct.items():counts[idx][var]+=n
            record("fullsamp07","post",target)
            memo=(key,fold)
            source_memo=(pid,fold)
            with np.load(data.ARCHIVE/"clocks"/roster[pid]["name"]) as src:
                source6=src["states"][4,fold,:2].ravel()
                for method in METHODS:
                    reused=(source_memo,method) in memory
                    if reused: x,w=memory[source_memo,method]
                    else: x,w=initial(src,fold,method,pid,noise(cov[pid],source6))
                    israw=method=="carrier_pf"
                    best=lambda cloud,weights: cloud[np.argmax(weights)] if israw else weighted(cloud,weights)
                    source_center=best(x,w); forecast,paths=predict(x,w,delta,method,memo)
                    pre6=best(forecast,w)
                    if israw:
                        tt,ss=observations(z,left,right,fold)
                        postw=carrier_weights(forecast,w,tt,ss)
                    else:
                        residual=forecast-target6
                        ss=np.linalg.solve(np.linalg.cholesky(noise(cov[key],target6)),residual.T).T
                        postw=softmax(np.log(np.maximum(w,1.e-300))-.5*np.square(ss).sum(axis=1))
                    post6=best(forecast,postw)
                    pre9=to9(pre6[None])[0]; post9=to9(post6[None])[0]
                    if not israw: post9[2]=target[2]
                    record(method,"pre",pre9,forecast if israw else None,w if israw else None)
                    record(method,"post",post9,forecast if israw else None,postw if israw else None)
                    if israw:memory[memo,method]=(forecast,postw)
                    else:memory[memo,method]=resample(forecast,postw,(memo,method))
                    fields=dict(recording=key[0],clock=key[1],fold=fold,prior_rec=pid[0],prior_clock=pid[1],dt_s=delta,method=method)
                    state_rows.append(fields|dict(previous_posterior=reused,effective_before=1/(w@w),effective_after=1/(postw@postw),particle_count=len(w),frames=len(ids))|
                                      state_fields(source_center,"source_")|state_fields(pre6,"pre_")|state_fields(post6,"post_"))
                    if method=="state_pf":
                        for frac,center in paths.items():gap_rows.append(fields|{"fraction":frac}|state_fields(center))
        for (method,phase),pieces in agg.items():
            es=np.concatenate(pieces); median=np.median(es,axis=0); links_median=np.median(mid[method,phase],axis=0)
            base=dict(recording=key[0],clock=key[1],cycle=r["cycle"],norad=cov[key]["norad"],method=method,phase=phase,held=len(es),
                      pos_m=median[0],vel_mps=median[1],rf_mid_pos_m=links_median[0],rf_mid_vel_mps=links_median[1])
            for (band,j),n in counts[method,phase].items():
                base[f"{band}{j}_hits"],base[f"{band}{j}_qualified"]=n
            scans.append(base)
    data.save_table(OUT/"fold-states.csv",state_rows);data.save_table(OUT/"gap-path.csv",gap_rows)
    data.save_table(OUT/"scans.csv",scans)
    with (OUT/"held-rows.csv").open("w") as f:
        w=csv.writer(f);w.writerow(["recording","clock","fold","slot","counter8"]);w.writerows(held_keys)
    assert len(set(held_keys))==len(held_keys)==23047
    report={"scans":len(groups),"folds":len(links),"frames":len(held_keys),"with_previous_posterior":sum(r["previous_posterior"] for r in state_rows if r["method"]=="state_pf"),"methods":{}}
    for method,phase in sorted({(r["method"],r["phase"]) for r in scans}):
        rows=[r for r in scans if (r["method"],r["phase"])==(method,phase)]
        result={k:float(np.median([r[k] for r in rows])) for k in ("pos_m","vel_mps","rf_mid_pos_m","rf_mid_vel_mps")}
        for band in BANDS:
            result[band+"_percent"]=[100*sum(r[f"{band}{j}_hits"] for r in rows)/sum(r[f"{band}{j}_qualified"] for r in rows) for j in range(4)]
        report["methods"][method+"_"+phase]=result
        if method=="fullsamp07":
            assert sum(r["all0_qualified"] for r in rows)==2073655
            assert sum(r["all0_hits"] for r in rows)==1462119
    (OUT/"summary.json").write_text(json.dumps(report,indent=2)+"\n")
    print(json.dumps(report,indent=2),flush=True)


if __name__=="__main__":study()
