"""Compare typical RF length scales with the 50 km square prior."""
import csv
import json
from pathlib import Path
import sys

import numpy as np
from scipy.optimize import brentq

FOLDER = Path(__file__).resolve().parent
STUDY = FOLDER.parents[1]
sys.path.insert(0, str(STUDY / "figures"))
from world_geometry import gradients


def box_cdf(radius, half_width=25.):
    if radius <= 0:
        return 0.
    if radius <= half_width:
        return np.pi * radius**2 / (4*half_width**2)
    if radius >= np.sqrt(2)*half_width:
        return 1.
    segment=radius**2*np.arccos(half_width/radius)-half_width*np.sqrt(radius**2-half_width**2)
    return (np.pi*radius**2-4*segment)/(4*half_width**2)


def analyze():
    nobs = np.array([1,2,4,8,16])
    prior_var = 50.**2/12
    cal=json.loads((STUDY/"figures/world-geometry.json").read_text())
    with np.load(STUDY/"noise/noise.npz") as z:
        tdf=float(z["t_df"])
        scale=z["t_scale"]
    state_noise=np.array(cal["pooled_projected_state_covariance"])
    # A two-dimensional Student location likelihood has expected information
    # (nu+2)/(nu+4) times its inverse scatter. Add an approximate orbit-error
    # term as the same extra dispersion in both experiments.
    covariances={
        "gaussian":np.array(cal["calibration_timing_covariance"])+state_noise,
        "student":(tdf+4)/(tdf+2)*scale+state_noise,
    }
    data=[]
    for rep in range(8):
        suffix=f"-{rep}" if rep else ""
        with np.load(STUDY/f"sky/sequences{suffix}.npz") as z:
            time=(z["time_ns"]-z["time_ns"][:,:1])/1.e9
            pos,vel,acc=z["true_p"],z["true_v"],z["true_a"]
            lat,lon=np.deg2rad(z["true_site_lat_deg"]),np.deg2rad(z["true_site_lon_deg"])
            sites=z["true_site_ecef_m"]
        for i,site in enumerate(sites):
            east=np.array([-np.sin(lon[i]),np.cos(lon[i]),0.])
            north=np.array([-np.sin(lat[i])*np.cos(lon[i]),-np.sin(lat[i])*np.sin(lon[i]),np.cos(lat[i])])
            directions=np.column_stack((east,north))
            gg,gh=gradients(site,pos[i],vel[i],acc[i])
            H=np.zeros((16,2,4))
            H[:,0,:2]=1e3*gg@directions
            H[:,1,:2]=1e3*gh@directions
            H[:,0,2]=1
            H[:,0,3]=time[i]
            H[:,1,3]=1
            for method,cov in covariances.items():
                info=(H.transpose(0,2,1) @ np.linalg.solve(cov,H)).cumsum(axis=0)[nobs-1]
                info[:,2,2]+=1/cal["clock_bias_sd_mps"]**2
                info[:,3,3]+=1/cal["clock_drift_sd_mps2"]**2
                F=info[:,:2,:2]-info[:,:2,2:] @ np.linalg.solve(info[:,2:,2:],info[:,2:,:2])
                eigen=np.maximum(np.linalg.eigvalsh(F),1.e-30)
                # Unit radius in the local likelihood. The larger eigenvalue
                # identifies the better-determined direction.
                weak,strong=(1/np.sqrt(eigen)).T
                for j,k in enumerate(nobs):
                    combined=1/(eigen[j]+1/prior_var)
                    data.append((rep,i,int(k),method,strong[j],weak[j],np.sqrt(sum(combined))))
    with (FOLDER/"information-by-sequence.csv").open("w") as fp:
        writer=csv.writer(fp)
        writer.writerow(["repeat","case","n","model","best_rf_sd_km","worst_rf_sd_km","prior_plus_rf_rms_km"])
        writer.writerows(data)
    stats={"exact_center_distribution":{
        "median_km":brentq(lambda x:box_cdf(x)-.5,0,36),
        "p90_km":brentq(lambda x:box_cdf(x)-.9,0,36),
        "mean_km":25/3*(np.sqrt(2)+np.log1p(np.sqrt(2))),
        "rms_km":np.sqrt(2*prior_var),
        "per_axis_sd_km":np.sqrt(prior_var),
        "fraction_within_5_km":box_cdf(5),
        "fraction_within_10_km":box_cdf(10),
        "max_km":25*np.sqrt(2),
    }}
    for method in covariances:
        stats[method]={}
        for n in nobs:
            arr=np.array([r[4:] for r in data if r[2]==n and r[3]==method])
            stats[method][int(n)]={
                "median_best_rf_sd_km":np.median(arr[:,0]),
                "median_worst_rf_sd_km":np.median(arr[:,1]),
                "median_prior_plus_rf_rms_km":np.median(arr[:,2]),
                "fraction_RF_more_precise_one_axis":np.mean(arr[:,0]<np.sqrt(prior_var)),
                "fraction_RF_more_precise_both_axes":np.mean(arr[:,1]<np.sqrt(prior_var)),
            }
    (FOLDER/"information.json").write_text(json.dumps(stats,indent=2)+"\n")

if __name__=="__main__":
    analyze()
