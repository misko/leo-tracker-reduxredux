"""Integrate one finite receiver clock against all visible-emitter Student kernels."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import ctypes
import json
from pathlib import Path
import sys
import time

import numpy as np
from scipy.interpolate import RectBivariateSpline
from scipy.special import ndtr

HERE=Path(__file__).resolve().parent
BOX=HERE.parent
ROOT=BOX.parent
sys.path.insert(0,str(BOX))
sys.path.insert(0,str(ROOT/'inference'))
from boxgeo import forward, distance_km
from run import NOBS, surface

PTR=np.ctypeslib.ndpointer(dtype=np.float64,flags='C_CONTIGUOUS')
native=ctypes.CDLL(str(HERE/'integrate.so')).integrate
native.argtypes=[ctypes.c_int]*3+[ctypes.c_double]*3+[PTR]*4
native.restype=None

def load(repeat):
    suffix=f'-{repeat}' if repeat else ''
    with np.load(ROOT/f'sky/sequences{suffix}.npz') as s,np.load(ROOT/f'noise/noise{suffix}.npz') as n:
        t=np.ascontiguousarray((s['time_ns']-s['time_ns'][:,0,None])*1.e-9)
        y=np.stack((s['true_range_rate_mps'],s['true_range_accel_mps2']),axis=-1)+n['eps']
        y[:,:,0]+=n['shared_bias_mps'][:,None]+n['shared_drift_mps2'][:,None]*t
        y[:,:,1]+=n['shared_drift_mps2'][:,None]
        return (s['measured_p'],s['measured_v'],s['measured_a'],t,y,n['t_scale'],
                float(n['t_df']),s['true_site_lat_deg'],s['true_site_lon_deg'])

def geometrical_residual(surface_rows,pos,vel,acc,y):
    rho=pos[None,:,:]-surface_rows[:,None,:3]
    d=np.linalg.norm(rho,axis=2)
    u=rho/d[:,:,None]
    g=np.einsum('mij,ij->mi',u,vel)
    h=np.einsum('mij,ij->mi',u,acc)+(np.sum(vel*vel,axis=1)-g*g)/d
    return np.ascontiguousarray(y-np.stack((g,h),axis=-1))

def visibility(surface_rows,pos):
    clearance=surface_rows[:,3:]@pos.T-np.sum(surface_rows[:,:3]*surface_rows[:,3:],axis=1)[:,None]
    return np.cumsum(np.log(.001+.999*ndtr(clearance/5000.)),axis=1)[:,np.array(NOBS)-1]

def marginal(surface_rows,pos,vel,acc,y,scatter,df,t,opts):
    errors=geometrical_residual(surface_rows,pos,vel,acc,y)
    z=np.empty((len(errors),5))
    native(len(errors),opts.nb,opts.nd,2*opts.sigmas*299.792458/(opts.nb-1),
           2*opts.sigmas*5/(opts.nd-1),df,scatter,t,errors,z)
    return z

def coords(lat,lon,e,n):
    y,x=forward(lat,lon,e,n)
    return surface(y,x)

def run_case(job,archives,box,opts):
    repeat,i=job
    P,V,A,T,Y,S,nu,true_lats,true_lons=archives[repeat]
    clat,clon=box['center_lat'][repeat,i],box['center_lon'][repeat,i]
    te,tn=box['truth_east_km'][repeat,i],box['truth_north_km'][repeat,i]
    p,v,a,t,obs=P[i],V[i],A[i],T[i],Y[i]
    coarse=np.linspace(-25.,25.,opts.nodes)
    e,n=np.meshgrid(coarse,coarse,indexing='xy')
    grid=coords(clat,clon,e.ravel(),n.ravel())
    logcoarse=marginal(grid,p,v,a,obs,S,nu,t,opts).reshape(opts.nodes,opts.nodes,-1)
    nf=opts.cells; step=50/nf
    fine=np.linspace(-25+step/2,25-step/2,nf)
    e,n=np.meshgrid(fine,fine,indexing='xy')
    finegrid=coords(clat,clon,e.ravel(),n.ravel())
    logvis=visibility(finegrid,p).reshape(nf,nf,5)
    logp=logvis.copy()
    for k in range(5):
        logp[:,:,k]+=RectBivariateSpline(coarse,coarse,logcoarse[:,:,k])(fine,fine)
    # All fits are frozen before the true point is evaluated for HPD membership.
    true_grid=surface([true_lats[i]],[true_lons[i]])
    truelog=marginal(true_grid,p,v,a,obs,S,nu,t,opts)[0]+visibility(true_grid,p)[0]
    rows=[]
    for k,N in enumerate(NOBS):
        ll=logp[:,:,k].ravel()
        w=np.exp(ll-ll.max());w/=w.sum()
        ee,nn=w@e.ravel(),w@n.ravel()
        ey,ex=forward(clat,clon,ee,nn)
        order=np.argsort(-ll);cw=np.cumsum(w[order])
        def region_area(mass):
            ix=np.searchsorted(cw,mass)
            frac=(mass-(cw[ix-1] if ix else 0))/w[order[ix]]
            return (ix+frac)*step*step
        area=region_area(.9)
        rank=float(w[ll>truelog[k]].sum())
        rows.append(dict(repeat=repeat,case=i,n=N,estimate_east_km=ee,estimate_north_km=nn,
            estimate_lat_deg=float(ey),estimate_lon_deg=float(ex),
            error_km=float(distance_km(ey,ex,true_lats[i],true_lons[i])),
            area90_km2=area,covered90=int(rank<=.9),truth_rank=rank,
            center_error_km=np.hypot(te,tn),mean_shift_km=np.hypot(ee,nn),
            kl_bits=float(np.sum(w*np.log2(np.maximum(w,1e-300)*nf*nf)))))
        if hasattr(opts,'cutoffs'):
            mass=opts.cutoffs[N]
            rows[-1].update(cutoff=mass,calibrated_area_km2=region_area(mass),
                            calibrated_covered=int(rank<=mass))
    if opts.save_example and repeat==0 and i==0:
        np.savez_compressed(HERE/'example.npz',grid_km=fine,logp=logp,truth_east_km=te,truth_north_km=tn)
    return rows

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--nodes',type=int,default=13)
    ap.add_argument('--cells',type=int,default=100)
    ap.add_argument('--nb',type=int,default=151)
    ap.add_argument('--nd',type=int,default=97)
    ap.add_argument('--sigmas',type=float,default=6.)
    ap.add_argument('--repeats',nargs='+',type=int,default=list(range(8)))
    ap.add_argument('--stride',type=int,default=1)
    ap.add_argument('--workers',type=int,default=5)
    ap.add_argument('--name',default='estimates')
    ap.add_argument('--save-example',action='store_true')
    opts=ap.parse_args()
    with np.load(BOX/'boxes.npz') as ar: box=dict(ar)
    archives={j:load(j) for j in opts.repeats}
    jobs=[(j,i) for j in opts.repeats for i in range(0,256,opts.stride)]
    start=time.monotonic()
    with ThreadPoolExecutor(opts.workers) as pool, (HERE/(opts.name+'.csv')).open('w',buffering=1) as f:
        writer=None;rows=[]
        for rr in pool.map(lambda target:run_case(target,archives,box,opts),jobs):
            if writer is None:
                writer=csv.DictWriter(f,fieldnames=rr[0]);writer.writeheader()
            writer.writerows(rr); rows.extend(rr)
    results={}
    for N in NOBS:
        sel=[r for r in rows if r['n']==N]
        err=np.array([r['error_km'] for r in sel]);center=np.array([r['center_error_km'] for r in sel])
        results[N]=dict(count=len(err),p50_error_km=np.median(err),p90_error_km=np.percentile(err,90),
            within5=np.mean(err<=5),within10=np.mean(err<=10),within20=np.mean(err<=20),
            rms_error_km=np.sqrt(np.mean(err**2)),center_improved_fraction=np.mean(err<center),
            median_area90_km2=np.median([r['area90_km2'] for r in sel]),coverage90=np.mean([r['covered90'] for r in sel]),
            median_mean_shift_km=np.median([r['mean_shift_km'] for r in sel]),median_kl_bits=np.median([r['kl_bits'] for r in sel]))
    out=dict(wall_s=time.monotonic()-start,options=vars(opts),results=results)
    (HERE/(opts.name+'.json')).write_text(json.dumps(out,indent=2)+'\n')
    print(json.dumps(out),flush=True)
if __name__=='__main__': main()
