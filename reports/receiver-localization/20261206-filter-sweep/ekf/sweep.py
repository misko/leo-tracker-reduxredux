"""Offline covariance, gate and dynamics sweep for the matched six-state EKF."""
import csv
import itertools
import json
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
PREV = ROOT/"20261206-matched-filter-comparison"
WITHIN = ROOT/"20261206-within-second-filters/kalman"
GAP = ROOT/"20261206-fullsamp07-orbit-filters/kalman"
sys.path[:0] = [str(WITHIN),str(GAP)]
import evaluate as inside
import local
import run as outside

I = np.eye(6)
BASE = (30,3,.05)


@dataclass(frozen=True)
class Settings:
    p:float
    v:float
    q:float
    gate:float=1.
    inflation:float=1.
    orbit:bool=True

    @property
    def name(self):
        return f"p{self.p:g}_v{self.v:g}_q{self.q:g}_g{self.gate:g}_i{self.inflation:g}_{'orbit' if self.orbit else 'linear'}"

    def observation(self):
        return np.diag([self.p**2]*3+[self.v**2]*3)


CONFIGS = [Settings(*BASE)]
CONFIGS += [c for p,v,q in itertools.product((3,30,300),(.3,3,30),(.005,.05,.5,5))
            if (c:=Settings(p,v,q)) != CONFIGS[0]]
CONFIGS += [Settings(*BASE,gate=g) for g in (.1,10)]
CONFIGS += [Settings(*BASE,inflation=f) for f in (4,16)]
CONFIGS += [Settings(*BASE,orbit=False)]
assert len(CONFIGS)==len(set(CONFIGS))==41


def predict(x,cov,dt,cfg,is_inside):
    g=np.vstack((.5*dt**2*np.eye(3),dt*np.eye(3)))
    if cfg.orbit:
        if is_inside:
            xn,pp,f=inside.next_quarter(x,cov)
        else:
            xn,pp=outside.propagate(x,cov,dt)
            f=None
        if cfg.q!=.05:
            pp=pp+((cfg.q**2-.05**2)*g)@g.T
    else:
        f=np.block([[np.eye(3), dt*np.eye(3)],[np.zeros((3,3)),np.eye(3)]])
        xn,pp=f@x,f@cov@f.T+(cfg.q**2*g)@g.T
    return xn, cfg.inflation*pp, f


def passes(z,pred,c):
    innovation=z-pred
    return np.linalg.norm(innovation[:3])<10_000*c.gate and np.linalg.norm(innovation[3:])<200*c.gate


def update(z,p,pp,R,inside_order):
    # Preserve released floating-point operation order, including its microscopic-coordinate digits.
    gain = (np.linalg.solve((pp+R).T,pp.T).T if inside_order else np.linalg.solve(pp+R,pp.T).T)
    return p+gain@(z-p), (I-gain)@pp@(I-gain).T+gain@R@gain.T


def quarters(measurements,c):
    prior=np.full((4,6),np.nan)
    filt=prior.copy()
    covs=np.full((4,6,6),np.nan)
    pcovs=covs.copy(); transitions=covs.copy()
    accepted=rejected=0
    R=c.observation()
    for b,m in enumerate(measurements):
        if b and np.isfinite(filt[b-1]).all():
            prior[b],pcovs[b],transitions[b]=predict(filt[b-1],covs[b-1],.25,c,True)
            filt[b],covs[b]=prior[b],pcovs[b]
        if np.isfinite(m).all():
            z=m[:2].ravel()
            if not np.isfinite(filt[b]).all():
                filt[b],covs[b]=z,R
            elif passes(z,prior[b],c):
                filt[b],covs[b]=update(z,prior[b],pcovs[b],R,True)
                accepted+=1
            else:
                rejected+=1
    smooth=filt.copy()
    for b in (2,1,0):
        if np.isfinite(prior[b+1]).all():
            gain=np.linalg.solve(pcovs[b+1].T,(covs[b]@transitions[b+1].T).T).T
            smooth[b]+=gain@(smooth[b+1]-prior[b+1])
    return prior,smooth,accepted,rejected


def eval_state(s,dt):
    p,v,a=np.moveaxis(s,1,0)
    return np.concatenate((p+dt*v+.5*dt*dt*a,v+dt*a),axis=1)


class Score:
    def __init__(self,readers,truth):
        a,b=readers
        keep=(np.signbit(a)==np.signbit(b)) & (abs(a)>=.55) & (abs(b)>=.55)
        self.qual=self.pack(keep)
        self.measured=self.pack(np.signbit(a))
        self.den=np.bitwise_count(self.qual).sum((0,2))
        self.truth=truth

    @staticmethod
    def pack(a):
        return np.ascontiguousarray(np.packbits(a,axis=-1,bitorder="little")).view("<u8")[...,0]

    def grade(self,x):
        assert np.isfinite(x).all()
        bit=np.ascontiguousarray(x[:,:3]).view("<u8")
        matches=self.qual & ~(bit[:,None]^self.measured)
        hits=np.bitwise_count(matches).sum((0,2))
        e=np.median(np.linalg.norm((x-self.truth).reshape(-1,2,3),axis=2),axis=0)
        return dict(frames=len(x), pos_m=e[0],vel_mps=e[1],
             **{f"hit{j}":int(hits[j]) for j in range(4)},**{f"den{j}":int(self.den[j]) for j in range(4)})


def truth_table(r):
    rows=local.read(local.CAUSAL/"parts"/(r["name"][:-4]+".csv"))
    truth=np.array([[float(d[key]) for key in [*[f"truth_{a}_m" for a in "xyz"],*[f"truth_v{a}_mps" for a in "xyz"]]] for d in rows])
    return np.array([int(d["slot"]) for d in rows]),truth,rows


def within(configs=CONFIGS,keep=None):
    out=[]
    for r in local.read(WITHIN/"roster.csv"):
        if keep is not None and r["recording"] not in keep:
            continue
        obs,soft,_=local.load(r)
        with np.load(PREV/"inside/outputs"/r["name"]) as z:
            slots=z["slot"]
        ix=np.searchsorted(obs["slot"],slots)
        np.testing.assert_equal(obs["slot"][ix],slots)
        t=obs["time_s"][ix]; fold=obs["fold"][ix]; quarter=(4*t).astype(int)
        keys,truth,_=truth_table(r); take=np.searchsorted(keys,slots)
        np.testing.assert_equal(keys[take],slots)
        scores=Score((soft[ix,0],soft[ix,1]),truth[take])
        measurements=[]
        for f in range(4):
            with np.load(WITHIN/"local"/(r["name"][:-4]+f"-f{f}.npz")) as z:
                measurements.append(z["states"])
        for c in configs:
            X=np.full((2,len(ix),6),np.nan)
            n_a=n_r=0
            for f,m in enumerate(measurements):
                pri,smo,a,rej=quarters(m,c)
                n_a+=a;n_r+=rej
                for b in np.unique(quarter[fold==f]):
                    mask=(fold==f)&(quarter==b)
                    for mode,s in enumerate((pri[b],smo[b])):
                        raw=s if c.orbit else np.r_[s,np.zeros(3)]
                        X[mode,mask]=inside.orbit(raw,t[mask]-(b+.5)/4)
            for arm,mode in enumerate(("inside_forward","inside_complete")):
                out.append(dict(phase=mode,config=c.name,recording=r["recording"],clock=int(r["clock"]),
                                rf_pos_m="",rf_vel_mps="",accepted=n_a,rejected=n_r,**scores.grade(X[arm])))
    return out


def measurement(c,x,timing_sigma):
    drift=np.r_[x[3:],outside.accel(x[:3],x[3:]) if c.orbit else np.zeros(3)]
    return c.observation()+timing_sigma**2*np.outer(drift,drift)


def between(configs=CONFIGS,keep=None):
    roster={(r["recording"],int(r["clock"])):r for r in local.read(local.ARCHIVE/"roster.csv")}
    refstates=json.loads((PREV/"between-reference/fold-states.json").read_bytes())
    previous={(r["recording"],r["clock"],r["fold"]):r for r in refstates if r["method"]=="coast_fullsamp07"}
    current={(r["recording"],r["clock"],r["fold"]):r for r in refstates if r["method"]=="post_fullsamp07"}
    held=json.loads((PREV/"between-reference/held-rows.json").read_bytes())
    coverage=local.read(local.CAUSAL/"coverage.csv")
    timing={(r["recording"],int(r["clock"])):(int(r["hi_utc_ns"])-int(r["lo_utc_ns"]))*0.5e-9/np.sqrt(3) for r in coverage}
    memory=defaultdict(dict); out=[]
    for row in sorted(held,key=lambda r:min(v["epoch_utc_ns"] for k,v in current.items() if k[:2]==(r["recording"],r["clock"]))):
        rec,clock=row["recording"],int(row["clock"])
        if keep is not None and rec not in keep:
            continue
        r=roster[rec,clock]; slots=np.array(row["slots"]); fold=np.array(row["folds"])
        keys,truth,records=truth_table(r); ix=np.searchsorted(keys,slots)
        np.testing.assert_equal(keys[ix],slots)
        a,b=outside.bits.readers({(rec,str(clock)):r},rec,clock,records,[])
        scores=Score((a[ix],b[ix]),truth[ix])
        t=np.array([float(records[i]["time_s"])-.5 for i in ix])[:,None]
        for c in configs:
            states=np.full((2,4,3,3),np.nan); mids=[];na=nr=0
            for f in np.unique(fold):
                k=(rec,clock,f); e=previous[k]; raw=np.array(current[k]["state"])
                oldkey=(e["previous"],int(e["prior_clock"]),f)
                if oldkey in memory[c]:
                    x,cov=memory[c][oldkey]
                else:
                    x=np.array(e["prior_state"])[:2].ravel()
                    cov=measurement(c,x,timing[oldkey[:2]])
                dt=(int(e["epoch_utc_ns"])-int(e["prior_epoch_utc_ns"]))*1e-9
                pr,pcov,_=predict(x,cov,dt,c,False)
                z=raw[:2].ravel();R=measurement(c,z,timing[k[:2]])
                if passes(z,pr,c):
                    post,postcov=update(z,pr,pcov,R,False);na+=1
                else:
                    # A rejected inter-visit link restarts from the target observation.
                    post,postcov=z,R;nr+=1
                memory[c][k]=post,postcov
                states[0,f]=[pr[:3],pr[3:],outside.accel(pr[:3],pr[3:]) if c.orbit else np.zeros(3)]
                states[1,f]=[post[:3],post[3:],raw[2]]
                mids.append(np.linalg.norm((pr-z).reshape(2,3),axis=1))
            mid=np.median(mids,axis=0)
            for k,phase in enumerate(("gap","after_return")):
                out.append(dict(phase=phase,config=c.name,recording=rec,clock=clock,
                    rf_pos_m=mid[0] if k==0 else "",rf_vel_mps=mid[1] if k==0 else "",
                    accepted=na,rejected=nr,**scores.grade(eval_state(states[k,fold],t))))
    return out


def write(path,rows):
    with path.open("w") as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)


def parity(rows):
    ai={(r["recording"],r["method"]):r for r in local.read(PREV/"inside/per-scan.csv")}
    bi={(r["recording"],r["method"]):r for r in local.read(PREV/"between-reference/per-scan.csv")}
    max_diff=defaultdict(int)
    for r in rows:
        if r["config"]!=CONFIGS[0].name:continue
        phase=r["phase"];rec=r["recording"]
        ref=(ai[rec,{"inside_forward":"ekf_prior","inside_complete":"rts"}[phase]] if phase.startswith("inside") else
             bi[rec,{"after_return":"post_ekf","gap":"coast_ekf"}[phase]])
        for j in range(4):
            src=ref[f"hit{j}_0" if phase.startswith("inside") else f"all_hits{j}"]
            max_diff[phase]=max(max_diff[phase],abs(r[f"hit{j}"]-int(src)))
        pos=ref["position_m" if phase.startswith("inside") else "pos_m"]
        vel=ref["velocity_mps" if phase.startswith("inside") else "vel_mps"]
        np.testing.assert_allclose([r["pos_m"],r["vel_mps"]],[float(pos),float(vel)],rtol=0,atol=1e-7)
    assert max(max_diff.values())==0, max_diff


if __name__=="__main__":
    write(OUT/"configs.csv",[dict(config=c.name,**vars(c)) for c in CONFIGS])
    study=sys.argv[1]
    result=within() if study=="inside" else between()
    parity(result)
    write(OUT/(study+".csv"),result)
    print(study,len(result),flush=True)
