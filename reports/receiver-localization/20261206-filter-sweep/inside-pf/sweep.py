"""Matched one-second particle forecasts with a development-only selection."""
import csv
import json
import os
import sys
from pathlib import Path
from itertools import product

import numpy as np
from scipy.special import softmax

OUT = Path(__file__).resolve().parent
STUDY = OUT.parent
RESEARCH = STUDY.parent
MATCH = RESEARCH / "20261206-matched-filter-comparison/inside"
sys.path.insert(0, str(MATCH))
import run as baseline
from run import local, particle

GRID = [(n, s, beta, 3, "orbital") for n,s,beta in product((48,96,192),(0,0.25,1),(0.25,2,8))]
GRID += [(n,1,2,shells,force) for n in (48,96,192) for shells,force in ((1,"orbital"),(3,"linear"))]
DEFAULT=(48,1,2,3,"orbital")
PHASES=("forward","offline")
FIELDS=("hits","w1_hits","w2_hits","w3_hits","mid_hits","low_hits","brier_sum","position_m","velocity_mps")


def name(c):
    return f"prefix{c[0]}-scale{c[1]:g}-beta{c[2]:g}-shell{c[3]}-{c[4]}"


def split_rows(role):
    return {r["recording"] for r in local.read(STUDY/"partition.csv")
            if "inside" in r["roles"] and r["split"]==role}


def bank(fits, midpoint, scale, shells):
    if scale == 1 and shells == 3:
        p,w,_=particle.particles(fits,midpoint)
        return p,w
    order=[]
    for k in sorted(np.flatnonzero(fits["eligible"]),key=lambda k:-fits["raw_scores"][k]):
        if not any(np.array_equal(fits["states"][k],fits["states"][j]) for j in order):
            order.append(k)
    family=softmax(fits["raw_scores"][order]*16)
    if scale==0:
        return fits["states"][order], family
    states=[]; weights=[]
    sizes=[(2.,4.)] if shells==1 else [(.125,.5),(2.,4.),(16.,32.)]
    for k,prior in zip(order,family,strict=True):
        state=fits["states"][k]
        states.append(state);weights.append(prior*.5)
        for dp,dv in sizes:
            for axis,sgn,speed in product(range(3),(-1,1),(False,True)):
                p,v=state[:2].copy()
                if speed:
                    v[axis]+=sgn*scale*dv
                    p[axis]+=sgn*scale*dv*(.5-midpoint)
                else:
                    p[axis]+=sgn*scale*dp
                states.append(np.stack([p,v,particle.fullsamp06_joint.acceleration(p,v)]))
                weights.append(prior*.5/(12*len(sizes)))
    return np.array(states),np.array(weights)


def forecast(states,t,mid,force):
    dt=(t-.5)[:,None,None]
    p,v,a=states.transpose(1,0,2)
    if force=="orbital":
        return p+dt*v+.5*dt**2*a, v+dt*a
    origin_p,origin_v=particle.state_at(states,mid)
    return origin_p+(t-mid)[:,None,None]*origin_v, np.broadcast_to(origin_v,(len(t),len(v),3))


def score_bank(fits, train, matched, warm, times, soft, truth, scale, shells, force, betas):
    mid=times[warm].mean()
    states,prior=bank(fits,mid,scale,shells)
    init=np.log(np.maximum(prior,1e-300))
    updates=np.flatnonzero(train & (np.arange(len(train))>warm[-1]))
    cumulative=np.zeros((len(updates)+1,len(prior)))
    # Use blocks to limit intermediate sign data without changing per-frame evidence.
    for start in range(0,len(updates),32):
        group=updates[start:start+32]
        p,_=forecast(states,times[group],mid,force)
        obs=np.clip(soft[group,:,0,:,16:43].mean(1),-1,1)
        val=1.-2*(((p.view("<u8")[...,None]>>particle.BITS[16:43])&1).astype(bool))
        evidence=np.einsum("tnab,tab->tn",val,obs)
        den=abs(obs).sum((1,2))
        cumulative[start+1:start+len(group)+1]=evidence/np.where(den>0,den,1)[:,None]
    np.cumsum(cumulative,axis=0,out=cumulative)
    result={beta:np.empty((2,len(matched),len(FIELDS)),float) for beta in betas}
    for start in range(0,len(matched),24):
        group=matched[start:start+24]
        p,v=forecast(states,times[group],mid,force)
        delta=truth[group]
        bits=particle.bits_of(p)
        obs=np.signbit(soft[group,0])
        q=(obs==np.signbit(soft[group,1])) & (abs(soft[group,0])>=.55) & (abs(soft[group,1])>=.55)
        idx=np.searchsorted(updates,group)
        for beta in betas:
            out=result[beta]
            for phase,lik in enumerate((cumulative[idx],cumulative[-1:])):
                w=softmax(init+beta*lik,axis=1)
                w=np.broadcast_to(w,(len(group),len(prior)))
                best=np.argmax(w,axis=1)
                prob=np.einsum("tn,tnab->tab",w,bits)
                pred=np.where(abs(prob-.5)>1e-12,prob>.5,bits[np.arange(len(group)),best])
                hits=q&(pred[:,None]==obs)
                take=out[phase,start:start+len(group)]
                take[:,:4]=hits.sum((2,3))
                take[:,4]=hits[:,0,:,16:43].sum((1,2))
                take[:,5]=hits[:,0,:,:16].sum((1,2))
                take[:,6]=(q[:,0]*(prob-obs[:,0])**2).sum((1,2))
                take[:,7]=np.linalg.norm(p[np.arange(len(group)),best]-delta[:,:3],axis=1)
                take[:,8]=np.linalg.norm(v[np.arange(len(group)),best]-delta[:,3:],axis=1)
    return result,len(prior)


def load_fits(r,f,n,warm,t,soft):
    folder=OUT/"fits"
    folder.mkdir(exist_ok=True)
    path=folder/(r["name"][:-4]+f"-f{f}-n{n}.npz")
    if not path.exists():
        q=local.selector.fit(r["recording"],t[warm]-.5,np.rint(t[warm]*480e6).astype("i8")//480000,soft[warm])
        np.savez(path,**{k:q[k] for k in ("winner","eligible","raw_scores","states")})
    with np.load(path) as f:
        return {k:f[k] for k in f.files}


def evaluate(r,configs):
    z,soft,_=local.load(r)
    t,fold,clean=z["time_s"],z["fold"],z["clean"]
    with np.load(MATCH/"outputs"/r["name"]) as origin:
        ids=np.searchsorted(z["slot"],origin["slot"])
        np.testing.assert_array_equal(z["counter8"][ids],origin["counter8"])
        np.testing.assert_array_equal(fold[ids],origin["fold"])
        total=origin["total"].sum(0)
        original_counts=origin["counts"]
        original_err=origin["errors"]
    truth=np.full((len(t),6),np.nan)
    table=local.read(local.CAUSAL/"parts"/(r["name"][:-4]+".csv"))
    reference=np.searchsorted(z["slot"],[int(d["slot"]) for d in table])
    truth[reference]=[[float(d[c]) for c in [*[f"truth_{a}_m" for a in "xyz"],*[f"truth_v{a}_mps" for a in "xyz"]]] for d in table]
    assert np.isfinite(truth[ids]).all()
    configs=list(dict.fromkeys([DEFAULT,*configs]))
    result={c:np.zeros((2,len(ids),len(FIELDS))) for c in configs}
    refresh_support={c:0 for c in configs}
    particle_counts={c:[] for c in configs}
    for f in range(4):
        training=clean&(fold!=f)
        heldloc=np.flatnonzero(fold[ids]==f)
        held=ids[heldloc]
        required=set(configs)
        required.update((48,*c[1:]) for c in configs)
        unique=sorted({(n,s,h,d) for n,s,b,h,d in required})
        values={}; switches={}; sizes={}
        for n,s,h,d in unique:
            warm=np.flatnonzero(training)[:n]
            if len(warm)<n: continue
            fits=load_fits(r,f,n,warm,t,soft)
            if fits["winner"]<0: continue
            betas=sorted({b for nn,ss,b,hh,dd in required if (n,s,h,d)==(nn,ss,hh,dd)})
            scored,size=score_bank(fits,training,held,warm,t,soft,truth,s,h,d,betas)
            for b,val in scored.items():
                c=n,s,b,h,d;values[c]=val;switches[c]=held>warm[-1];sizes[c]=size
        for c in configs:
            fallback=(48,*c[1:])
            assert fallback in values and switches[fallback].all()
            used=c if c in values else fallback
            result[c][:,heldloc]=values[used]
            prior_rows=~switches[used]
            result[c][0,heldloc[prior_rows]]=values[fallback][0,prior_rows]
            refresh_support[c]+=int(switches[used].sum()) if used==c else 0
            particle_counts[c].append(sizes[used])
    for phase,k in enumerate((baseline.MODE["pf_forward"],baseline.MODE["pf_smooth"])):
        vals=result[DEFAULT][phase]
        np.testing.assert_array_equal(vals[:,:4],original_counts[k,:,:,0])
        np.testing.assert_array_equal(vals[:,4],original_counts[k,:,0,2])
        np.testing.assert_allclose(vals[:,7:],original_err[k],atol=2e-8,rtol=0.)
    rows=[]
    for c in configs:
        for phase,vals in zip(PHASES,result[c],strict=True):
            rows.append(dict(recording=r["recording"],phase=phase,setting=name(c),frames=len(vals),
                refreshed_frames=refresh_support[c],mean_particles=np.mean(particle_counts[c]),
                **{field:vals[:,k].sum() if k<7 else np.median(vals[:,k]) for k,field in enumerate(FIELDS)},
                **{f"den{k}":total[k,0] for k in range(4)},mid_den=total[0,2],low_den=total[0,1]))
    return rows


def batch(role,workers,worker):
    admitted=split_rows("confirmation" if role=="controls" else role)
    roster=[r for r in local.read(baseline.PREV/"kalman/roster.csv") if r["recording"] in admitted]
    configs=GRID
    if role in ("confirmation","controls"):
        chosen=json.loads((OUT/"selection.json").read_text())
        configs=[c for c in GRID if name(c) in chosen.values()]
        if role=="controls":
            configs=list(dict.fromkeys(control for n,s,b,h,d in configs
                      for control in ((n,s,b,h,"linear"),(n,s,0,h,d))))
    folder=OUT/role;folder.mkdir(exist_ok=True)
    for r in roster[worker::workers]:
        dest=folder/(r["recording"]+".csv")
        if not dest.exists():
            data=evaluate(r,configs)
            baseline.save(dest,data)
        print(r["recording"],flush=True)


if __name__=="__main__":
    batch(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]))
