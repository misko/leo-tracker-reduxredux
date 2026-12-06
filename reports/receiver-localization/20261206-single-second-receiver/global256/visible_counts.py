"""WGS84 geometric-visibility denominators for location-conditioned satellite selection."""
import json
import sys
from pathlib import Path
import numpy as np
from scipy.interpolate import RegularGridInterpolator

from make_orbits import HERE,propagate,read,write
sys.path.insert(0,str(HERE.parent))
from map_receiver import surface


def main():
    step=2.5
    lat=np.arange(-90+step/2,90,step)
    lon=np.arange(-180+step/2,180,step)
    r,up=surface(lat[:,None],lon[None,:])
    r,up=r.reshape(-1,3),up.reshape(-1,3)
    tangent=(r*up).sum(1)
    ledger=read(HERE/"orbit-sources.csv")
    with np.load(HERE/"orbits.npz") as z:
        epochs=z["time_ns"]
        benchmark=z["visible_count"]
        coords=np.column_stack((z["true_site_lat_deg"],z["true_site_lon_deg"]))
    times=np.unique(epochs)
    counts=[]; comparisons=[]
    for time in times:
        use=np.flatnonzero(epochs==time)
        source=ledger[use[0]]
        ref=dict(file=source["source_file"],catalog_sha256=source["source_sha256"])
        _,_,p,_,eligible,_=propagate(ref,time)
        points=np.ascontiguousarray(p[eligible,1].T)
        count=np.empty(len(r),int)
        for j in range(0,len(r),128):
            sl=slice(j,j+128)
            count[sl]=np.count_nonzero(up[sl]@points > tangent[sl,None],axis=1)
        grid=count.reshape(len(lat),len(lon))
        # Exact poles use all longitudes equivalently.
        pole,pole_up=surface(np.array([-90.,90.]),np.zeros(2))
        pole_count=np.count_nonzero(pole_up@points > (pole*pole_up).sum(1)[:,None],axis=1)
        data=np.vstack((np.full(grid.shape[1],pole_count[0]),grid,np.full(grid.shape[1],pole_count[1])))
        wrap=np.column_stack((data[:,-1],data,data[:,0]))
        interp=RegularGridInterpolator((np.r_[-90,lat,90],np.r_[lon[-1]-360,lon,lon[0]+360]),wrap)
        pred=interp(coords[use])
        for i,v in zip(use,pred):
            comparisons.append(dict(case=int(i),exact=int(benchmark[i]),interpolated=float(v),relative_error=v/benchmark[i]-1))
        counts.append((grid,pole_count))
    np.savez_compressed(HERE/"visible-counts.npz",lat=lat,lon=lon,time_ns=times,
                        counts=np.array([g for g,poles in counts],dtype=np.int16),
                        poles=np.array([poles for g,poles in counts],dtype=np.int16))
    write(HERE/"visible-count-validation.csv",comparisons)
    err=np.array([r["relative_error"] for r in comparisons])
    result=dict(absolute_relative_error_median_p90_max=np.quantile(abs(err),[.5,.9,1]).tolist(),mean_relative_bias=err.mean(),
                min_count=min(g.min().item() for g,_ in counts),max_count=max(g.max().item() for g,_ in counts))
    (HERE/"visible-count-validation.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result),flush=True)


if __name__=="__main__": main()
