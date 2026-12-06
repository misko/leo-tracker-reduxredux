"""Earth-surface inference from 16 RF-derived satellite states, timing pairs and elapsed time."""
import argparse
import csv
import ctypes
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
EARLIER = ROOT.parent / '20261206-single-second-receiver'
A = 6378137.
E2 = 1-(1-1/298.257223563)**2
MU = 3.986004418e14
W = 7.292115e-5
ROT = np.array([[0.,-W,0.],[W,0.,0.],[0.,0.,0.]])
NOBS = (1,2,4,8,16)
PTR = np.ctypeslib.ndpointer(np.float64,flags='C_CONTIGUOUS')
score = ctypes.CDLL(str(HERE/'score.so')).score
score.argtypes = [ctypes.c_int,PTR,PTR,PTR,ctypes.c_double,ctypes.c_double,ctypes.c_bool,PTR]
score.restype = None

def surface(lat, lon):
    lat,lon=np.broadcast_arrays(np.radians(lat),np.radians(lon))
    up=np.stack([np.cos(lat)*np.cos(lon),np.cos(lat)*np.sin(lon),np.sin(lat)],axis=-1)
    n=A/np.sqrt(1-E2*np.sin(lat)**2)
    r=up*n[...,None]*[1.,1.,1.-E2]
    return np.ascontiguousarray(np.concatenate([r,up],axis=-1))

def primitive(lat):
    u=np.sin(np.radians(lat))
    e=np.sqrt(E2)
    return (u/(1-E2*u*u)+np.arctanh(e*u)/e)/2

class Globe:
    def __init__(self, step):
        self.step=step
        centers=np.meshgrid(np.arange(-89.,90,2),np.arange(-179.,180,2),indexing='ij')
        lat,lon=[a.reshape(-1,1) for a in centers]
        self.tiles=surface(lat[:,0],lon[:,0])
        sub=np.arange(round(2/step))*step-1+step/2
        dy,dx=np.meshgrid(sub,sub,indexing='ij')
        lats=lat+dy.reshape(1,-1)
        self.grid=surface(lats,lon+dx.reshape(1,-1))
        self.area=A*A*(1-E2)*np.radians(step)*(primitive(lats+step/2)-primitive(lats-step/2))/1e6

    def candidates(self, states):
        p=states[0,:3]
        L=states[0,12:48].reshape(6,6)[:3]
        margin=10*np.sqrt(np.linalg.norm(L,2)**2+500**2)
        # Bound variation of geodetic up within the tile, plus the ellipsoid tangent term.
        guard=(np.linalg.norm(p)+A*E2)*np.radians(2.)
        coarse=np.sum((p-self.tiles[:,:3])*self.tiles[:,3:],axis=1)>-margin-guard
        grid=self.grid[coarse].reshape(-1,6)
        area=self.area[coarse].ravel()
        keep=np.sum((p-grid[:,:3])*grid[:,3:],axis=1)>-margin
        return np.ascontiguousarray(grid[keep]),area[keep]

def state_rows(p_in,v_in,y,t,donors):
    # Recenter the calibrated state error in each measured orbit's own local basis.
    rows=[]
    mean=donors.mean(axis=0)
    factor=np.linalg.cholesky(np.cov(donors.T))
    for p0,v0,obs,dt in zip(p_in,v_in,y,t,strict=True):
        rad=p0/np.linalg.norm(p0)
        normal=np.cross(p0,v0+ROT@p0)
        normal/=np.linalg.norm(normal)
        B=np.column_stack([rad,np.cross(normal,rad),normal])
        p=p0-B@mean[:3]
        v=v0-B@mean[3:]
        d=np.linalg.norm(p)
        a=-MU*p/d**3-2*ROT@v-ROT@ROT@p
        da=-MU*(np.eye(3)-3*np.outer(p,p)/d**2)/d**3-ROT@ROT
        L=np.concatenate([B@factor[:3],B@factor[3:]])
        rows.append(np.r_[p,v,a,obs,dt,L.ravel(),da.ravel()])
    return np.ascontiguousarray(rows)

def evaluate(grid,states,rf,sb,sd,sky):
    result=np.empty((len(grid),5))
    score(len(grid),grid,states,rf,sb,sd,sky,result)
    return result

def invert(globe, states, rf, sb, sd, sky):
    grid,area=globe.candidates(states)
    logp=evaluate(grid,states,rf,sb,sd,sky)
    out=[]
    for k,n in enumerate(NOBS):
        mask=np.isfinite(logp[:,k])
        if not np.any(mask):
            raise ValueError(f'No support at N={n}')
        ll=logp[mask,k]
        up=grid[mask,3:]
        cell=area[mask]
        weight=np.exp(ll-ll.max())*cell
        total=weight.sum()
        mean=weight@up/total
        mean/=np.linalg.norm(mean)
        # HPD contour is a density threshold. Account fractionally for exact ties in its area.
        order=np.argsort(-ll)
        ix=np.searchsorted(np.cumsum(weight[order]),0.9*total)
        threshold=ll[order[ix]]
        above=ll>threshold
        frac=np.clip((0.9*total-weight[above].sum())/weight[ll==threshold].sum(),0,1)
        area90=cell[above].sum()+frac*cell[ll==threshold].sum()
        mode=up[np.argmax(ll)]
        out.append(dict(n=n,estimate_lat_deg=np.degrees(np.arcsin(mean[2])),
                        estimate_lon_deg=np.degrees(np.arctan2(mean[1],mean[0])),
                        mode_lat_deg=np.degrees(np.arcsin(mode[2])),
                        mode_lon_deg=np.degrees(np.arctan2(mode[1],mode[0])),
                        area90_km2=area90,hpd_threshold=threshold,hpd_tie_fraction=frac,
                        effective_cells=total**2/np.sum(weight**2)))
    return out

def error_km(lat,lon,truth):
    u=surface(lat,lon)[...,3:]
    return 6371.0088*np.arctan2(np.linalg.norm(np.cross(u,truth)),np.dot(u,truth))

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--repeat',type=int,default=0)
    ap.add_argument('--first',type=int,default=0)
    ap.add_argument('--end',type=int,default=256)
    ap.add_argument('--step',type=float,default=.25)
    ap.add_argument('--methods',nargs='+',default=['shared-clock'])
    ap.add_argument('--output',type=Path,required=True)
    args=ap.parse_args()
    suf=f'-{args.repeat}' if args.repeat else ''
    with np.load(ROOT/'sky'/f'sequences{suf}.npz') as ar: data=dict(ar)
    with np.load(ROOT/'noise'/f'noise{suf}.npz') as ar: noise=dict(ar)
    donors=np.genfromtxt(EARLIER/'global256/development-state-errors-rtn.csv',
                         delimiter=',',skip_header=1,usecols=range(2,8))
    rf=np.ascontiguousarray(noise['sample_covariance'])
    globe=Globe(args.step)
    writer=None
    with args.output.open('w') as f:
        for i in range(args.first,args.end):
            t=(data['time_ns'][i]-data['time_ns'][i,0])*1e-9
            # Simulator exposes only these measurements and estimated states to invert().
            truth_pair=np.column_stack([data['true_range_rate_mps'][i],data['true_range_accel_mps2'][i]])
            b=noise['shared_bias_mps'][i]
            d=noise['shared_drift_mps2'][i]
            clock=np.column_stack((b+d*t,np.full(16,d)))
            y=truth_pair+noise['eps'][i]+clock-noise['calibration_centered_errors'].mean(axis=0)
            for method in args.methods:
                sb,sd=float(noise['bias_sd_mps']),float(noise['drift_sd_mps2'])
                known=method=='known-clock'
                sky=method=='visibility-only'
                if known: sb,sd=1.e-7,1.e-7
                elif method=='broad-clock': sb,sd=10000.,100.
                elif method not in ('shared-clock','visibility-only'): raise ValueError(method)
                states=state_rows(data['measured_p'][i],data['measured_v'][i],
                                  y-clock if known else y,t,donors)
                rows=invert(globe,states,rf,sb,sd,sky)
                # Ground truth enters only after all five estimates and regions are frozen.
                true_lat=data['true_site_lat_deg'][i]
                true_lon=data['true_site_lon_deg'][i]
                true=surface([true_lat],[true_lon])
                truth_ll=evaluate(true,states,rf,sb,sd,sky)[0]
                for k,row in enumerate(rows):
                    threshold=row.pop('hpd_threshold')
                    fraction=row.pop('hpd_tie_fraction')
                    covered=float(truth_ll[k]>threshold) if truth_ll[k]!=threshold else fraction
                    row.update(case=i,repeat=args.repeat,method=method,step_deg=args.step,
                               true_lat_deg=true_lat,true_lon_deg=true_lon,
                               covered90=covered,error_km=error_km(row['estimate_lat_deg'],row['estimate_lon_deg'],true[0,3:]),
                               mode_error_km=error_km(row['mode_lat_deg'],row['mode_lon_deg'],true[0,3:]))
                    if writer is None:
                        writer=csv.DictWriter(f,fieldnames=row.keys());writer.writeheader()
                    writer.writerow(row)
            if i%16==0: f.flush()
if __name__=='__main__':
    main()
