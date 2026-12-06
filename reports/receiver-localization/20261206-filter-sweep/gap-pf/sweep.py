"""Paired bootstrap PF hyperparameters on frozen rooftop revisits."""
import csv
import itertools
import json
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
import numpy as np
from scipy.special import ndtri, softmax
from scipy.stats import qmc

OUT=Path(__file__).resolve().parent
OLD=OUT.parents[1]/"20261206-matched-filter-comparison/between"
sys.path.insert(0,str(OLD))
import particle as pf

NS=(256,1024,4096)
QS=(.005,.05,.5)
RS=(.25,1.,4.)
BASE=(4096,.05,1.,"orbit")
CV=(*BASE[:3],"linear")
GRID=[(*x,"orbit") for x in itertools.product(NS,QS,RS)]
CSV=pf.data.load_table
write=pf.data.save_table


def code(c):
    n,q,r,force=c
    return f"{force}-n{n}-a{q:g}-r{r:g}"


def normals(n,d,key):
    u=qmc.Sobol(d,scramble=True,seed=pf.seed(key)).random_base2(n.bit_length()-2)
    a=ndtri(u)
    return np.r_[a,-a]


def start(src,fold,method,source_key,cov,n):
    return src+normals(n,6,(source_key,fold,method,"initial"))@np.linalg.cholesky(cov).T, np.full(n,1/n)


def clouds(x,dt,key,method,n,force):
    # Same random draws for each measurement/process scale at a particle count.
    a=normals(n,3,(key,method,"acceleration"))
    perm=np.random.default_rng(pf.seed((key,method,"process-permutation"))).permutation(n)
    a=a[perm]
    if force=="linear":
        xp=x.copy()
        xp[:,:3]+=dt*x[:,3:]
    else:
        xp=x
        for _ in pf.FRAC:
            xp=pf.advance(xp,.25*dt)
    return xp,a


def inputs(split):
    partitions={(r["recording"],r["clock"]):r for r in CSV(OUT.parent/"partition.csv")}
    roster={(r["recording"],r["clock"]):r for r in CSV(pf.data.ARCHIVE/"roster.csv")}
    coverage={(r["recording"],r["clock"]):r for r in CSV(pf.data.CAUSAL/"coverage.csv") if int(r["paired"])}
    links=defaultdict(list)
    for row in CSV(pf.STUDY/"hybrid/folds.csv"):
        key=row["recording"],row["clock"]
        if partitions[key]["split"]==split:links[key].append(row)
    result=[]
    for key in sorted(links,key=lambda k:int(coverage[k]["midpoint_utc_ns"])):
        r=roster[key]
        ref={int(v["counter8"]):v for v in CSV(pf.data.CAUSAL/"parts"/(Path(r["name"]).stem+".csv"))}
        with np.load(pf.data.ARCHIVE/"clocks"/r["name"]) as z, np.load(r["native_path"]) as raw, np.load(r["rf_path"]) as alt:
            for source in (raw,alt):
                for f in ("fold","counter8","slot","time_s"):np.testing.assert_array_equal(source[f],z[f])
            assert str(z["native_sha"])==r["native_sha"] and str(z["rf_sha"])==r["rf_sha"]
            left,right=raw["soft"][:,0],alt["sss_bounded"]
            packet=[]
            for link in links[key]:
                f=int(link["fold"]); prior=(link["prior_rec"],link["prior_clock"])
                assert partitions[prior]["group"]==partitions[key]["group"] and partitions[prior]["split"]==split
                dt=(int(coverage[key]["midpoint_utc_ns"])-int(coverage[prior]["midpoint_utc_ns"]))*1.e-9
                i=np.flatnonzero(z["clean"] & (z["fold"]==f) & np.isin(z["counter8"],list(ref)))
                fs=[ref[int(t)] for t in z["counter8"][i]]
                np.testing.assert_equal(z["slot"][i].tolist(),[int(v["slot"]) for v in fs])
                assert len(i)==int(link["frames"])
                st=z["states"][4,f]
                with np.load(pf.data.ARCHIVE/"clocks"/roster[prior]["name"]) as old:
                    src=old["states"][4,f,:2].ravel()
                target=st[:2].ravel()
                co=pf.noise(coverage[key],target)
                observed=np.signbit(left[i])
                ok=(observed==np.signbit(right[i])) & (np.abs(left[i])>=.55) & (np.abs(right[i])>=.55)
                truth=np.array([[float(v[col]) for col in [*[f"truth_{a}_m" for a in "xyz"],*[f"truth_v{a}_mps" for a in "xyz"]]] for v in fs])
                packet.append(dict(fold=f,prior=prior,dt=dt,source=src,target=target,acc=st[2],
                    source_cov=pf.noise(coverage[prior],src),target_chol=np.linalg.cholesky(co),t=z["time_s"][i]-.5,
                    obs=observed,qual=ok,truth=truth))
        result.append((key,packet,partitions[key]))
    return result


def compute(packets, confs, split, method):
    states={}; rows=[]
    for key,obs,p in packets:
        results=defaultdict(list)
        for d in obs:
            f=d["fold"]; previous=d["prior"]; memo=(key,f); dt=d["dt"]
            starts={}; dynamic={}
            for c in confs:
                n,q,r,force=c
                priorid=(c,previous,f)
                if priorid in states:
                    x,w=states.pop(priorid)
                    central,a=clouds(x,dt,memo,method,n,force)
                else:
                    if n not in starts:
                        starts[n]=start(d["source"],f,method,previous,d["source_cov"],n)
                    x,w=starts[n]
                    if (n,force) not in dynamic:dynamic[n,force]=clouds(x,dt,memo,method,n,force)
                    central,a=dynamic[n,force]
                a=a*q
                prior=central+np.c_[.5*dt*dt*a,dt*a]
                prior_center=pf.weighted(prior,w)
                difference=prior-d["target"]
                whitened=np.linalg.solve(d["target_chol"],difference.T).T
                updated=softmax(np.log(np.maximum(w,1.e-300))-.5*np.sum(whitened**2,axis=1)/r**2)
                posterior=pf.weighted(prior,updated)
                states[c,key,f]=pf.resample(prior,updated,(memo,method))
                prior9,post9=pf.to9(np.array([prior_center,posterior]))
                if force=="linear":prior9[2]=0.
                post9[2]=d["acc"]
                for phase,st in (("pre",prior9),("post",post9)):
                    gap=np.linalg.norm((st[:2].ravel()-d["target"]).reshape(2,3),axis=1)
                    counts=pf.sign_counts(pf.readouts(st,d["t"]),d["obs"],d["qual"])
                    results[c,phase].append((pf.score_state(st,d["t"],d["truth"]),gap,counts,1/(updated@updated)))
        for (c,phase),folds in results.items():
            errors=np.concatenate([a for a,*_ in folds])
            pos,vel=np.median(errors,axis=0)
            gp,gv=np.median([b for _,b,_,_ in folds],axis=0)
            row=dict(config=code(c),split=split,scramble=method,recording=key[0],clock=key[1],group=p["group"],phase=phase,held=len(errors),
                     pos_m=pos,vel_mps=vel,rf_mid_pos_m=gp,rf_mid_vel_mps=gv,ess_median=float(np.median([v[3] for v in folds])))
            for band in pf.BANDS:
                for j in range(4):
                    ct=sum((np.asarray(f[2][band,j]) for f in folds),start=np.zeros(2,dtype=int))
                    row[f"{band}{j}_hits"],row[f"{band}{j}_qualified"]=ct
            rows.append(row)
        # Retain only predecessor states that can feed a later enrolled visit.
        states={k:v for k,v in states.items() if (k[1],k[2]) in FUTURE[key]}
    return rows


def ready(split):
    pack=inputs(split)
    future=set()
    for key,entries,_ in reversed(pack):
        FUTURE[key]=future.copy()
        future.update((d["prior"],d["fold"]) for d in entries)
    return pack


FUTURE={}


def summarize(rows):
    by=defaultdict(list)
    for r in rows:by[r["config"],r["split"],r["scramble"],r["phase"]].append(r)
    summary=[]
    for (cfg,split,method,phase),rr in by.items():
        s=dict(config=cfg,split=split,scramble=method,phase=phase,scans=len(rr),held=sum(int(v["held"]) for v in rr))
        for k in ("pos_m","vel_mps","rf_mid_pos_m","rf_mid_vel_mps","ess_median"):
            s[k]=float(np.median([float(v[k]) for v in rr]))
        for band in pf.BANDS:
            pct=[100*sum(int(v[f"{band}{j}_hits"]) for v in rr)/sum(int(v[f"{band}{j}_qualified"]) for v in rr) for j in range(4)]
            s[f"{band}_target_pct"]=pct[0]
            s[f"{band}_target_minus_control_pp"]=pct[0]-np.mean(pct[1:])
        summary.append(s)
    return summary


def choose(summary,phase,k,sign):
    lookup={s["config"]:s for s in summary if s["phase"]==phase}
    data={c:sign*lookup[code(c)][k] for c in GRID}
    best=min(data.values())
    def rank(c):
        return sum(abs(arr.index(c[i])-arr.index(BASE[i])) for i,arr in enumerate((NS,QS,RS))),code(c)
    return min((c for c,v in data.items() if v<=best+1.e-5),key=rank)


def verify(rows):
    old={(r["recording"],r["clock"],r["method"],r["phase"]):r for r in CSV(OLD/"scans.csv")}
    checked=0
    for row in rows:
        if row["config"]!=code(BASE):continue
        ref=old[row["recording"],row["clock"],row["scramble"],row["phase"]]
        for k in ref:
            if k.endswith("_hits") or k.endswith("_qualified") or k=="held":assert int(row[k])==int(ref[k]),(k,row,ref)
            if k in ("pos_m","vel_mps","rf_mid_pos_m","rf_mid_vel_mps"):np.testing.assert_allclose(float(row[k]),float(ref[k]),atol=2.e-8,rtol=0)
        checked+=1
    return checked


def main():
    if len(sys.argv)>1:
        n=int(sys.argv[1])
        rr=compute(ready("development"),[c for c in GRID+[CV] if c[0]==n],"development","state_pf")
        verify(rr)
        write(OUT/f"dev-{n}.csv",rr)
        return
    children=[subprocess.Popen([sys.executable,__file__,str(n)]) for n in NS]
    assert all(v==0 for v in [p.wait() for p in children])
    dev=[v for n in NS for v in CSV(OUT/f"dev-{n}.csv")]
    s=summarize(dev)
    selected={"bits":choose(s,"post","all_target_minus_control_pp",-1),
              "pre_velocity":choose(s,"pre","rf_mid_vel_mps",1),
              "tle_velocity":choose(s,"post","vel_mps",1)}
    lock=OUT/"selected.json"
    lock.write_text(json.dumps({k:code(v) for k,v in selected.items()},indent=2)+"\n")
    configs=sorted({*selected.values(),BASE})
    pack=ready("confirmation")
    conf=compute(pack,configs+[CV],"confirmation","state_pf")+compute(pack,configs,"confirmation","state_pf_replica")
    n=verify(dev+conf)
    write(OUT/"per-config-scan.csv",dev+conf)
    write(OUT/"metrics.csv",summarize(dev+conf))
    print("locked",lock.read_text(),"parity",n,"per-scan rows",len(dev+conf))

if __name__=="__main__":main()
