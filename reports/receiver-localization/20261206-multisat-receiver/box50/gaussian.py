"""Condition the existing FULLSAMP07 Gaussian surface likelihood on a known box."""
import argparse
import csv
from pathlib import Path
import sys
import numpy as np

from boxgeo import HERE, forward, distance_km
sys.path.insert(0,str(HERE.parent/'inference'))
from run import EARLIER, ROOT, NOBS, state_rows, surface, evaluate

def summarize_grid(e,n,ll,step,contour_masses):
    if not np.any(np.isfinite(ll)):
        raise ArithmeticError('Receiver box has zero modeled probability')
    weights=np.exp(ll-np.max(ll))
    weights/=weights.sum()
    mean_e,mean_n=weights@e,weights@n
    order=np.argsort(-ll)
    cumulative=np.cumsum(weights[order])
    ixs=np.searchsorted(cumulative,contour_masses)
    above=np.where(ixs>0,cumulative[np.maximum(ixs-1,0)],0)
    areas=(ixs+(contour_masses-above)/weights[order[ixs]])*step**2
    valid=weights>0
    kl=weights[valid]@np.log2(weights[valid]*len(ll))
    return mean_e,mean_n,ll[order[ixs]],areas,kl

def primary(args):
    ids=range(args.start,args.stop)
    width=50; step=width/args.cells
    coords=(np.arange(args.cells)+.5)*step-width/2
    e,n=[a.ravel() for a in np.meshgrid(coords,coords)]
    boxes=np.load(HERE/'boxes.npz')
    donors=np.genfromtxt(EARLIER/'global256/development-state-errors-rtn.csv',delimiter=',',skip_header=1,usecols=range(2,8))
    cdf=np.array([.90,.95])
    records=[]
    for rep in args.repeats:
        suffix=f'-{rep}' if rep else ''
        with np.load(ROOT/f'sky/sequences{suffix}.npz') as z: sky=dict(z)
        with np.load(ROOT/f'noise/noise{suffix}.npz') as z: noise=dict(z)
        cov=np.ascontiguousarray(noise['sample_covariance'])
        for i in ids:
            clat,clon=(boxes[k][rep,i] for k in ('center_lat','center_lon'))
            lat,lon=forward(clat,clon,e,n)
            xyz=surface(lat,lon)
            t=(sky['time_ns'][i]-sky['time_ns'][i,0])*1.e-9
            d=noise['shared_drift_mps2'][i]
            y=np.column_stack((sky['true_range_rate_mps'][i]+noise['shared_bias_mps'][i]+d*t,
                               sky['true_range_accel_mps2'][i]+d))
            y+=noise['eps'][i]-noise['calibration_centered_errors'].mean(0)
            states=state_rows(sky['measured_p'][i],sky['measured_v'][i],y,t,donors)
            model=(states,cov,float(noise['bias_sd_mps']),float(noise['drift_sd_mps2']),False)
            ll=evaluate(xyz,*model)
            solutions=[summarize_grid(e,n,ll[:,k],step,cdf) for k in range(5)]
            # Validation only follows computation of all estimates and contours.
            true_lat,true_lon=sky['true_site_lat_deg'][i],sky['true_site_lon_deg'][i]
            truthll=evaluate(surface([true_lat],[true_lon]),*model)[0]
            base=float(distance_km(clat,clon,true_lat,true_lon))
            for k,(me,mn,threshold,area,kl) in enumerate(solutions):
                plat,plon=forward(clat,clon,me,mn)
                records.append(dict(repeat=rep,case=i,n=NOBS[k],method='bounded-gaussian-mean',
                    est_east_km=me,est_north_km=mn,error_km=float(distance_km(plat,plon,true_lat,true_lon)),
                    area90_km2=area[0],covered90=int(truthll[k]>=threshold[0]),area95_km2=area[1],
                    covered95=int(truthll[k]>=threshold[1]),center_error_km=base,kl_to_prior_bits=kl,
                    true_east_km=boxes['truth_east_km'][rep,i],true_north_km=boxes['truth_north_km'][rep,i]))
    with args.output.open('w') as f:
        wr=csv.DictWriter(f,fieldnames=records[0]);wr.writeheader();wr.writerows(records)

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--repeats',type=int,nargs='+',default=list(range(8)))
    parser.add_argument('--start',type=int,default=0)
    parser.add_argument('--stop',type=int,default=256)
    parser.add_argument('--cells',type=int,default=50)
    parser.add_argument('--output',type=Path,default=HERE/'gaussian.csv')
    primary(parser.parse_args())
