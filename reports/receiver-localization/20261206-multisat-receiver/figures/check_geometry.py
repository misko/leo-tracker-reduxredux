"""Test the dense map's fixed-sky simplification on the true sequential trajectories."""
import json
import numpy as np
from scipy.stats import spearmanr
from world_geometry import HERE, STUDY, OLD, COUNTS, read, propagate, performance, gradients


def main():
    settings=json.loads((HERE/"world-geometry.json").read_text())
    W=np.linalg.inv(np.array(settings["calibration_timing_covariance"])+settings["pooled_projected_state_covariance"])
    db,dd=settings["clock_bias_sd_mps"],settings["clock_drift_sd_mps2"]
    ledger=read(OLD/"orbit-sources.csv")
    catalog_by_epoch={int(row["epoch_ns"]):row for row in ledger}
    epochs={}
    for t,row in catalog_by_epoch.items():
        ref=dict(file=row["source_file"],catalog_sha256=row["source_sha256"])
        cat,_,p,v,_,_=propagate(ref,t)
        epochs[t]=({int(n):j for j,n in enumerate(cat.satellite_numbers)},p[:,1],v[:,1],v[:,2]-v[:,0])
    ratios=[]
    below=[]
    true=[]
    for f in sorted((STUDY/"sky").glob("sequences*.npz")):
        with np.load(f) as z:
            snapshots={key:z[key] for key in z.files}
        for i,site in enumerate(snapshots["true_site_ecef_m"]):
            times=snapshots["time_ns"][i]
            cat,p,v,a=epochs[times[0]]
            ids=[cat[int(n)] for n in snapshots["norad"][i]]
            lat,lon=np.deg2rad([snapshots["true_site_lat_deg"][i],snapshots["true_site_lon_deg"][i]])
            up=np.array([np.cos(lat)*np.cos(lon),np.cos(lat)*np.sin(lon),np.sin(lat)])
            east=np.array([-np.sin(lon),np.cos(lon),0.])
            axes=np.column_stack((east,np.cross(up,east)))
            base=gradients(site,p[ids],v[ids],a[ids])
            actual=gradients(site,*(snapshots[k][i] for k in ("true_p","true_v","true_a")))
            g=np.vstack([base[0]@axes,actual[0]@axes])
            h=np.vstack([base[1]@axes,actual[1]@axes])
            ix=np.arange(32).reshape(2,16)
            span=(times-times[0])*1e-9
            fixed,moving=performance(g,h,ix,np.broadcast_to(span,ix.shape),W,db,dd)
            ratios.append(fixed/moving)
            below.append((p[ids]-site)@up<=0)
            true.append(moving)
    ratios=np.array(ratios)
    assert np.allclose(ratios[:,0],1,rtol=1e-8)
    maps=np.load(HERE/"world-geometry.npz")
    half_ranks=[spearmanr(x.ravel(),y.ravel()).statistic for x,y in zip(
        maps["odd_radius_km"].T,maps["even_radius_km"].T,strict=True)]
    result=dict(sequences=len(ratios),counts=COUNTS.tolist(),
        epoch_fixed_over_evolving_radius_p10_median_p90=np.quantile(ratios,[.1,.5,.9],axis=0).T.tolist(),
        fraction_events_originally_below_horizon=np.mean(below),true_local_radius_median_km=np.median(true,axis=0).tolist(),
        odd_even_epoch_geocell_rank_correlation=half_ranks)
    (HERE/"geometry-check.json").write_text(json.dumps(result,indent=2)+"\n")


if __name__=="__main__":
    main()
