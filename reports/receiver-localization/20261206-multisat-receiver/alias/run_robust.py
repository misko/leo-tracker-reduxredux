"""Matched global multi-start MAP sensitivity on the primary 256 simulated sequences."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import ctypes
from functools import lru_cache
import json
from pathlib import Path
import sys

import numpy as np
from scipy.special import ndtr

OUT = Path(__file__).resolve().parent
ROOT = OUT.parent
sys.path.insert(0, str(ROOT.parent / "20261206-single-second-receiver"))
from map_receiver import surface

DBL = np.ctypeslib.ndpointer(dtype=np.float64,flags="C_CONTIGUOUS")
LIB = ctypes.CDLL(str(OUT/"robust.so")).robust
LIB.argtypes = [ctypes.c_int]*5+[ctypes.c_double]*2+[DBL]*8
LIB.restype = None
METHODS = ("top-gaussian", "top-gaussian-empirical", "top-student", "bank-student")


def distance_km(y0,x0,y1,x1):
    la0,la1=np.deg2rad([y0,y1])
    h=np.sin((la0-la1)/2)**2+np.cos(la0)*np.cos(la1)*np.sin(np.deg2rad(x0-x1)/2)**2
    return 2*6371.0088*np.arcsin(np.sqrt(np.clip(h,0,1)))


@lru_cache(maxsize=8)
def data(repeat=0, conditional=False):
    suffix=f"-{repeat}" if repeat else ""
    with np.load(ROOT/f"sky/sequences{suffix}.npz") as s, np.load(ROOT/f"noise/noise{suffix}.npz") as n:
        times = (s["time_ns"]-s["time_ns"][:,0,None])*1e-9
        observ = np.stack((s["true_range_rate_mps"],s["true_range_accel_mps2"]), axis=-1) + n["eps"]
        observ[:,:,0] += n["shared_bias_mps"][:,None]+n["shared_drift_mps2"][:,None]*times
        observ[:,:,1] += n["shared_drift_mps2"][:,None]
        scale,df,cov = n["t_scale"],float(n["t_df"]),n["sample_covariance"]
        if conditional:
            top=np.concatenate([s[k] for k in ("measured_p","measured_v","measured_a")],axis=-1)[:,:,None,:]
            return times,observ,scale,df,None,None,top,cov
    with np.load(OUT/"branch-states.npz") as b:
        states = np.concatenate([b[k] for k in ("measured_p","measured_v","measured_a")],axis=-1)
        weights = b["weight"]
    with np.load(OUT/"top-states.npz") as t:
        top = np.concatenate([t[k] for k in ("measured_p","measured_v","measured_a")],axis=-1)[:,:,None,:]
    return times, observ, scale, df, states, weights, top, cov


def normalize(coords):
    lat = (coords[:,0]+180.)%360.-180.
    lon = coords[:,1]+np.where(abs(lat)>90.,180.,0.)
    lat = np.where(lat>90.,180.-lat,np.where(lat< -90.,-180.-lat,lat))
    return np.unique(np.round(np.column_stack((lat,(lon+180.)%360.-180.)),6),axis=0)


@lru_cache(maxsize=2)
def coarse_grid(step):
    la,lo=np.meshgrid(np.arange(-90+step/2,90.,step),np.arange(-180+step/2,180.,step),indexing="ij")
    coords=np.column_stack((la.ravel(),lo.ravel()))
    r,u=surface(coords[:,0],coords[:,1])
    return coords,r,u


def bounds(r,u,states,weights):
    """Upper bound from visibility and the maximum unit-height residual kernels."""
    above = np.zeros(len(r))
    tangent = np.einsum("ij,ij->i",r,u)
    for state,weight in zip(states,weights,strict=True):
        keep = weight>0
        earth_heights = u @ state[keep,:3].T - tangent[:,None]
        vis = .001 + .999*ndtr(earth_heights/5000.)
        above += np.log(vis @ weight[keep])
    return above


def pick(coords, scores, cutoff, nmax=5):
    _,up=surface(coords[:,0],coords[:,1])
    bound=np.cos(np.deg2rad(cutoff))
    selected=[]
    for i in np.argsort(-scores):
        if not np.isfinite(scores[i]):
            break
        if not selected or np.all(up[selected] @ up[i]<bound):
            selected.append(i)
            if len(selected)==nmax:
                break
    return np.array(selected)


def solve(times,observ,states,weights,mode,scale,df,coarse,coarse_steps,local_steps,bias_sd):
    n=len(times)
    states,weights,times,observ,scale=map(np.ascontiguousarray,(states,weights,times,observ,scale))
    def evaluate(r,u,iters):
        scores=np.empty(len(r))
        LIB(len(r),n,weights.shape[1],mode,iters,df,1/bias_sd**2,scale,
            np.ascontiguousarray(r),np.ascontiguousarray(u),states,weights,times,observ,scores)
        return scores
    coords,r,u=coarse_grid(coarse)
    ceiling=bounds(r,u,states,weights)
    first=np.argsort(-ceiling)[:40]
    first_scores=evaluate(r[first],u[first],coarse_steps)
    valid=ceiling>=first_scores.max()-2
    scores=np.full(len(r),-np.inf)
    scores[valid]=evaluate(r[valid],u[valid],coarse_steps)
    seeds=coords[pick(coords,scores,coarse*1.4)]
    previous=coarse
    for step in (coarse/5,coarse/20,coarse/80,coarse/320):
        offsets=np.arange(-np.ceil(previous/step*1.15),np.ceil(previous/step*1.15)+1)*step
        dy,dx=np.meshgrid(offsets,offsets,indexing="ij")
        delta=np.column_stack((dy.ravel(),dx.ravel()))
        coords=normalize((seeds[:,None,:]+delta[None,:,:]).reshape(-1,2))
        rr,uu=surface(coords[:,0],coords[:,1])
        scores=evaluate(rr,uu,local_steps)
        seeds=coords[pick(coords,scores,step*1.4)]
        previous=step
    ix=int(np.argmax(scores))
    return *coords[ix],scores[ix],np.count_nonzero(valid)


def run(job):
    i,n,coarse,coarse_steps,local_steps,repeat,conditional,bias_sd,methods=job
    times,observ,scatter,df,states,w,top,cov=data(repeat,conditional)
    rows=[]
    for method in methods:
        bank=method=="bank-student"
        if bank and conditional:
            continue
        candidates=states[i,:n] if bank else top[i,:n]
        weights=w[i,:n] if bank else np.ones((n,1))
        lat,lon,score,cells=solve(times[i,:n],observ[i,:n],candidates,weights,
            int("student" in method),cov if method=="top-gaussian-empirical" else scatter,
            df,coarse,coarse_steps,local_steps,bias_sd)
        rows.append(dict(site=i,repeat=repeat,n=n,method=method,lat=lat,lon=lon,profile_score=score,
                         evaluated_coarse_cells=cells))
    return rows


def main(args):
    indices=list(range(0,256,args.stride))
    conditional=bool(args.conditional_repeats)
    repeats=args.conditional_repeats or [0]
    jobs=[(i,n,args.step,args.coarse_steps,args.local_steps,repeat,conditional,args.bias_sd,args.methods)
          for repeat in repeats for i in indices for n in args.n]
    for repeat in repeats:
        data(repeat,conditional)
    coarse_grid(args.step)
    with ThreadPoolExecutor(args.workers) as ex:
        chunks=ex.map(run,jobs,chunksize=1)
        with (OUT/(args.name+".csv")).open("w",buffering=1) as out:
            writer=None
            with np.load(ROOT/"sky/sequences.npz") as sky:
                truth_lat=sky["true_site_lat_deg"]
                truth_lon=sky["true_site_lon_deg"]
            rows=[]
            for chunk in chunks:
                for row in chunk:
                    i=row["site"]
                    row["error_km"]=distance_km(truth_lat[i],truth_lon[i],row["lat"],row["lon"])
                    if writer is None:
                        writer=csv.DictWriter(out,fieldnames=row.keys()); writer.writeheader()
                    writer.writerow(row)
                    rows.append(row)
    info={}
    for n in args.n:
        info[n]={}
        for m in METHODS:
            x=np.array([r["error_km"] for r in rows if r["n"]==n and r["method"]==m])
            if not len(x):
                continue
            info[n][m]=dict(n=len(x),median=float(np.median(x)),p90=float(np.quantile(x,.9)),
                            p95=float(np.quantile(x,.95)),max=float(np.max(x)))
    (OUT/(args.name+".json")).write_text(json.dumps(info,indent=2)+"\n")
    print(json.dumps(info,indent=2))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--workers",type=int,default=4)
    p.add_argument("--stride",type=int,default=1)
    p.add_argument("--n",type=int,nargs="+",default=[4,8,16])
    p.add_argument("--step",type=float,default=4.)
    p.add_argument("--coarse-steps",type=int,default=6)
    p.add_argument("--local-steps",type=int,default=14)
    p.add_argument("--name",default="robust")
    p.add_argument("--conditional-repeats",type=int,nargs="+",choices=range(8))
    p.add_argument("--bias-sd",type=float,default=float("inf"))
    p.add_argument("--methods",choices=METHODS,nargs="+",default=METHODS)
    main(p.parse_args())
