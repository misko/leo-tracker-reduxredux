"""Generate FULLSAMP07-like measurements at the DS30 site and epoch, using the same 50 km offer."""
import argparse
import csv
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
from summarize import truth_position


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--study",type=Path,required=True,help="20261206-multisat-receiver study with compiled kernels")
    p.add_argument("--repo",type=Path,default=Path.cwd())
    p.add_argument("--archive",type=Path,required=True)
    p.add_argument("--region",type=Path,required=True)
    p.add_argument("--replay-json",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    root=args.study.resolve()
    sys.path[:0]=[str(root/"sky"),str(root/"box50/student"),str(root/"box50")]
    from make_sequences import catalog_block, original, select_at
    from boxgeo import GEOD
    from study import run_case

    offer=json.loads(args.region.read_bytes())
    assert offer["width_km"]==50
    lat,lon=truth_position(args.repo)
    clat,clon=offer["center"]
    replay=json.loads(args.replay_json.read_bytes())
    start=replay["runs"][0]["first_delivery_utc_ns"]
    snapshots=sorted((args.archive/"archive/space-track").glob("*.tle"))
    threshold=start-500_000_000
    path=max((f for f in snapshots if int(f.name.split("-")[0])<threshold),key=lambda f:int(f.name.split("-")[0]))
    received,digest=path.stem.split("-")
    n_draws=128
    seed=202612060016
    gen=np.random.default_rng(seed)
    elapsed=np.column_stack((np.zeros(n_draws,dtype=int),np.cumsum(gen.integers(1,6,(n_draws,15)),axis=1)))
    norads,knots=None,None
    _,_,_,epochs,norads,knots,pos,vel,errors=catalog_block(
        dict(source_file=str(path),source_sha256=digest),start,int(elapsed.max()))
    true_site=original.geodetic_to_ecef_km(lat,lon,0)*1e3
    la,lo=np.deg2rad([lat,lon])
    normal=np.array([np.cos(la)*np.cos(lo),np.cos(la)*np.sin(lo),np.sin(la)])
    candidates={}
    for gap in np.unique(elapsed):
        idx=2*gap+1
        valid=np.all(errors[:,idx-1:idx+2]==0,axis=1)&(epochs<knots[idx]-.5e9)&(epochs>knots[idx]-3*original.DAY)
        candidates[gap]=select_at(idx,pos,valid,true_site,normal)
    donor_file=root.parent/"20261206-single-second-receiver/global256/development-state-errors-rtn.csv"
    with donor_file.open() as f:
        residual=np.array([[float(r[key]) for key in ("dr_m","dt_m","dn_m","dvr_mps","dvt_mps","dvn_mps")]
                           for r in csv.DictReader(f)]).reshape(-1,2,3)
    shape=(n_draws,16,3)
    p_obs,v_obs,a_obs=(np.empty(shape) for _ in range(3))
    rates=np.empty((n_draws,16,2))
    for i, gaps in enumerate(elapsed):
        used=set()
        for j,gap in enumerate(gaps):
            idx=2*gap+1
            pool=candidates[gap]
            ix=gen.choice(pool[~np.isin(pool,list(used))]) if used else gen.choice(pool)
            used.add(ix)
            q,v=pos[ix,idx],vel[ix,idx]
            a=vel[ix,idx+1]-vel[ix,idx-1]
            rates[i,j]=original.rate(true_site,q,v,a)
            dp,dv=residual[gen.integers(len(residual))]@original.rtn(q,v).T
            p_obs[i,j],v_obs[i,j]=q+dp,v+dv
            a_obs[i,j]=original.grav(q+dp,v+dv)
        assert len(used)==16
    with np.load(root/"noise/noise.npz") as err:
        rates+=err["eps"][:n_draws]
        rates[:,:,0]+=err["shared_bias_mps"][:n_draws,None]+err["shared_drift_mps2"][:n_draws,None]*elapsed
        rates[:,:,1]+=err["shared_drift_mps2"][:n_draws,None]
        archive={0:(p_obs,v_obs,a_obs,elapsed.astype(float),rates,err["t_scale"],float(err["t_df"]),
                    np.full(n_draws,lat),np.full(n_draws,lon))}
    az,_,metres=GEOD.inv(clon,clat,lon,lat)
    box={k:np.full((1,n_draws),v) for k,v in (
        ("center_lat",clat),("center_lon",clon),("truth_east_km",metres/1000*np.sin(np.radians(az))),
        ("truth_north_km",metres/1000*np.cos(np.radians(az))))}
    opt=SimpleNamespace(nodes=13,cells=100,nb=151,nd=97,sigmas=6.,save_example=False)
    rows=[r for i in range(n_draws) for r in run_case((0,i),archive,box,opt)]
    summary={}
    for n in (1,2,4,8,16):
        col=np.array([r["error_km"] for r in rows if r["n"]==n])
        summary[n]=dict(median_km=float(np.median(col)),p90_km=float(np.percentile(col,90)),within_10_km=int(sum(col<=10)),
                        median_span_s=float(np.median(elapsed[:,n-1])),better_than_geodesic_box_center=int(sum(col<metres/1000)))
    result=dict(simulated=True,seed=seed,draws=n_draws,first_midpoint_utc_ns=start,element_digest=digest,
                catalog_received_utc_ns=int(received),visible_at_first=len(candidates[0]),center_wgs84_error_km=metres/1000,
                available_catalog_satellites=len(norads),counts=summary)
    args.output.write_text(json.dumps(result,indent=2)+"\n")

if __name__=="__main__":
    main()
