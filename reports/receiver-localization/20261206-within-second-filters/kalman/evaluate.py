"""Evaluate sequential and batch fusions of independent RF quarter measurements."""
import json

import numpy as np
from scipy.linalg import expm

from local import CAUSAL, OUT, load, read, save
from tools.rooftop_burst_replay.fullsamp06_joint import acceleration

MODELS=("fullsamp07","same_quarter","prior_quarter","ekf_prior","rts")
R=np.diag([30.**2]*3+[3.**2]*3)
I=np.eye(6)
SHIFTS=np.arange(64,dtype=np.uint64)


def drift(x):
    return np.r_[x[3:], acceleration(x[:3],x[3:])]


def next_quarter(x,cov):
    dt=.25
    k1=drift(x)
    k2=drift(x+dt*k1/2)
    k3=drift(x+dt*k2/2)
    k4=drift(x+dt*k3)
    xn=x+(dt/6)*(k1+2*k2+2*k3+k4)
    jac=np.stack([(drift(x+e)-drift(x-e))/2 for e in I],axis=1)
    f=expm(jac*dt)
    g=np.vstack([.5*dt**2*np.eye(3),dt*np.eye(3)])
    return xn, f@cov@f.T + .05**2*g@g.T, f


def fuse(locals):
    prior=np.full((4,6),np.nan)
    filt=prior.copy()
    covs=np.full((4,6,6),np.nan)
    predicted_cov=covs.copy()
    transitions=covs.copy()
    updated=np.zeros(4,bool)
    gated=np.zeros(4,bool)
    for q,local in enumerate(locals):
        if q and np.isfinite(filt[q-1]).all():
            prior[q],predicted_cov[q],transitions[q]=next_quarter(filt[q-1],covs[q-1])
            filt[q],covs[q]=prior[q],predicted_cov[q]
        if not np.isfinite(local).all():
            continue
        z=local[:2].ravel()
        if not np.all(np.isfinite(filt[q])):
            filt[q],covs[q]=z,R
            continue
        innov=z-prior[q]
        if np.linalg.norm(innov[:3])>=10000 or np.linalg.norm(innov[3:])>=200:
            gated[q]=True
            continue
        gain=np.linalg.solve((predicted_cov[q]+R).T,predicted_cov[q].T).T
        filt[q]=prior[q]+gain@innov
        covs[q]=(I-gain)@predicted_cov[q]@(I-gain).T+gain@R@gain.T
        updated[q]=True
    smooth=filt.copy()
    for q in (2,1,0):
        if np.isfinite(prior[q+1]).all():
            gain=np.linalg.solve(predicted_cov[q+1].T, (covs[q]@transitions[q+1].T).T).T
            smooth[q]+=gain@(smooth[q+1]-prior[q+1])
    return prior,smooth,updated,gated


def orbit(x,dt):
    p,v=x[:3],x[3:6]
    a=x[6:] if len(x)==9 else acceleration(p,v)
    d=dt[:,None]
    return np.column_stack([p+d*v+.5*d*d*a,v+d*a])


def score(r):
    obs, soft, normal=load(r)
    t=obs["time_s"]
    blocks=(t*4).astype(int)
    x=np.full((len(MODELS),len(t),6),np.nan)
    updates=gated=local_count=0
    for f in range(4):
        with np.load(OUT/"local"/(r["name"][:-4]+f"-f{f}.npz")) as cache:
            local=cache["states"]
        ekf,smooth,acc,rej=fuse(local)
        updates+=sum(acc); gated+=sum(rej); local_count+=np.isfinite(local[:,0,0]).sum()
        for q in range(4):
            ids=obs["clean"] & (obs["fold"]==f) & (blocks==q)
            d=t[ids]-(q+.5)/4
            x[0,ids]=orbit(normal[f].ravel(),t[ids]-.5)
            if np.isfinite(local[q]).all():
                x[1,ids]=orbit(local[q].ravel(),d)
            previous=np.flatnonzero(np.isfinite(local[:q,0,0]))
            if len(previous):
                j=previous[-1]
                x[2,ids]=orbit(local[j].ravel(),t[ids]-(j+.5)/4)
            for m,s in ((3,ekf),(4,smooth)):
                if np.isfinite(s[q]).all():
                    x[m,ids]=orbit(s[q],d)
    data=read(CAUSAL/"parts"/(r["name"][:-4]+".csv"))
    idx=np.searchsorted(obs["slot"],[int(p["slot"]) for p in data])
    np.testing.assert_array_equal(obs["counter8"][idx],[int(p["counter8"]) for p in data])
    np.testing.assert_array_equal(obs["fold"][idx],[int(p["fold"]) for p in data])
    xyz=np.array([[float(p[f"p7_{a}_m"]) for a in "xyz"] for p in data])
    np.testing.assert_array_equal(x[0,idx,:3],xyz)
    truth=np.array([[float(p[k]) for k in [*[f"truth_{a}_m" for a in "xyz"],
                                           *[f"truth_v{a}_mps" for a in "xyz"]]] for p in data])
    joint=np.isfinite(x[:,idx]).all((0,2))
    ix=idx[joint]
    mask=soft[ix]
    qual=(np.signbit(mask[:,0])==np.signbit(mask[:,1])) & (np.abs(mask[:,0])>=.55) & (np.abs(mask[:,1])>=.55)
    rows,quarters=[],[]
    for m,name in enumerate(MODELS):
        y=x[m,ix]
        e=y-truth[joint]
        bit=((np.ascontiguousarray(y[:,:3]).view("<u8")[:,:,None]>>SHIFTS)&1).astype(bool)
        hit=qual & (bit[:,None]==np.signbit(mask[:,0]))
        for q in range(4):
            take=blocks[ix]==q
            if not take.any():
                continue
            ring=dict(recording=r["recording"],model=name,quarter=q+1,held_frames=int(take.sum()))
            for band,s in (("all",slice(None)),("mid",slice(16,43)),("low",slice(0,16))):
                vhit=hit[take,...,s].sum((0,2,3))
                den=qual[take,...,s].sum((0,2,3))
                for pl in range(4):
                    ring[f"{band}{pl}_hits"]=int(vhit[pl])
                    ring[f"{band}{pl}_total"]=int(den[pl])
            quarters.append(ring)
        row=dict(recording=r["recording"],clock=r["clock"],norad=r["norad"],model=name,native=len(idx),
                 frames=len(ix),burnin=int(np.sum(blocks[idx]==0)), available=int(np.isfinite(x[m,idx]).all(1).sum()),
                 local_fits=int(local_count),update=int(updates),rejected=int(gated),
                 pos=float(np.median(np.linalg.norm(e[:,:3],axis=1))),
                 vel=float(np.median(np.linalg.norm(e[:,3:],axis=1))))
        for band,s in (("all",slice(None)),("mid",slice(16,43)),("low",slice(0,16))):
            counts=hit[...,s].sum((0,2,3))
            total=qual[...,s].sum((0,2,3))
            for i in range(4):
                row[f"{band}{i}_hits"]=int(counts[i])
                row[f"{band}{i}_total"]=int(total[i])
        rows.append(row)
    batch=[]
    keep=np.isfinite(x[[0,4]][:,idx]).all((0,2))
    take=idx[keep]
    for m in (0,4):
        signs=((np.ascontiguousarray(x[m,take,:3]).view("<u8")[...,None]>>SHIFTS)&1).astype(bool)
        s=soft[take,:,0]
        mask=(np.signbit(s[:,0])==np.signbit(s[:,1])) & (abs(s[:,0])>=.55) & (abs(s[:,1])>=.55)
        err=x[m,take]-truth[keep]
        batch.append(dict(recording=r["recording"],model=MODELS[m],frames=len(take),hits=int((mask&(signs==np.signbit(s[:,0]))).sum()),total=int(mask.sum()),
                          pos=float(np.median(np.linalg.norm(err[:,:3],axis=1))),vel=float(np.median(np.linalg.norm(err[:,3:],axis=1)))))
    return rows,quarters,batch


def main():
    parts=[score(r) for r in read(OUT/"roster.csv")]
    rows=sum([p[0] for p in parts],[])
    save(OUT/"per-quarter.csv",sum([p[1] for p in parts],[]))
    save(OUT/"offline-full-clip.csv",sum([p[2] for p in parts],[]))
    save(OUT/"per-scan.csv",rows)
    summary={}
    for m in MODELS:
        group=[r for r in rows if r["model"]==m]
        metrics={k:sum(r[k] for r in group) for k in ("native","burnin","frames","available","local_fits","update","rejected")}
        metrics["median_position_error_m"]=float(np.median([r["pos"] for r in group]))
        metrics["median_velocity_error_mps"]=float(np.median([r["vel"] for r in group]))
        metrics["p90_position_error_m"]=float(np.percentile([r["pos"] for r in group],90))
        metrics["p90_velocity_error_mps"]=float(np.percentile([r["vel"] for r in group],90))
        for band in ("all","mid","low"):
            metrics[band]=[sum(r[f"{band}{i}_hits"] for r in group)/sum(r[f"{band}{i}_total"] for r in group) for i in range(4)]
        summary[m]=metrics
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    print({k:[s["frames"],s["all"][0],s["median_position_error_m"],s["median_velocity_error_mps"]] for k,s in summary.items()})


if __name__=="__main__":
    main()
