"""Infer each receiver on Earth from its own single noisy measurement pair."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import numpy as np

OUT=Path(__file__).resolve().parent
sys.path.insert(0,str(OUT.parent))
from map_receiver import Grid, RATE_BIAS_SD, geometry, geometry_errors, read, surface, write


def noise():
    table=read(OUT/"noise-per-spacecraft.csv")
    values=lambda rows:np.array([[float(r["rate_error_mps"]),float(r["accel_error_mps2"])] for r in rows])
    calibrate=[r for r in table if r["split"]=="calibration"]
    test=[r for r in table if r["split"]=="test"]
    assert set(r["norad"] for r in calibrate).isdisjoint(r["norad"] for r in test) and len(test)==len(calibrate)==66
    ref=values(calibrate)
    sd=np.maximum([20.,2.],np.diff(np.quantile(ref,[.25,.75],axis=0),axis=0)[0]/1.349*len(ref)**(-1/6))
    rng=np.random.default_rng(742601)
    ids=np.concatenate([rng.permutation(len(test)) for _ in range(4)])[:256]
    rng.shuffle(ids)
    return ref,sd,values(test)[ids],[test[i]["norad"] for i in ids]


def prepare(step):
    global grid,cal,bw,errors,donors,orbits,sd_pos,sd_vel,count_at
    from scipy.interpolate import RegularGridInterpolator
    grid=Grid(step)
    cal,bw,errors,donors=noise()
    with np.load(OUT/"orbits.npz",allow_pickle=False) as z:
        orbits={k:z[k] for k in ("case","true_site_lat_deg","true_site_lon_deg","true_site_ecef_m","true_range_rate_mps",
                                "true_range_accel_mps2","elevation_deg","measured_p","measured_v","measured_a",
                                "prior_p","prior_v","prior_a","time_ns")}
    count_at={}
    with np.load(OUT/"visible-counts.npz") as z:
        lats=np.r_[-90.,z["lat"],90.]
        lons=np.r_[z["lon"][-1]-360,z["lon"],z["lon"][0]+360]
        for t,field,poles in zip(z["time_ns"],z["counts"],z["poles"],strict=True):
            array=np.vstack((np.full(field.shape[1],poles[0]),field,np.full(field.shape[1],poles[1])))
            count_at[t]=RegularGridInterpolator((lats,lons),np.column_stack((array[:,-1],array,array[:,0])))
    archive=read(OUT.parent/"blind-state/development/diagnostics.csv")
    residual=lambda cols:np.array([[float(r[c]) for c in cols] for r in archive])
    sd_pos=np.sqrt(np.mean(residual(["dx_m","dy_m","dz_m"])**2))
    sd_vel=np.sqrt(np.mean(residual(["dvx_mps","dvy_mps","dvz_mps"])**2))


def estimates(data, measured,p,v,a,prior_only=False):
    g,h,gp,gv,hp,hv=geometry(data,p,v,a)
    vg,vh,cross=geometry_errors(gp,gv,hp,hv,sd_pos,sd_vel)
    vg+=bw[0]**2
    vh+=bw[1]**2
    det=vg*vh-cross**2
    broad=50.**2
    det_d=det+vg*broad
    rg,rh=measured[0]-g,measured[1]-h
    d={k:np.zeros(len(g)) for k in (["prior-tle"] if prior_only else ["rate","slope","both","one-ppm","added-drift"])}
    for center_g,center_h in cal:
        x=rg-center_g
        y=rh-center_h
        quad=vh*x*x-2*cross*x*y+vg*y*y
        key="prior-tle" if prior_only else "both"
        d[key]+=np.exp(-.5*quad/det)
        if prior_only: continue
        d["rate"]+=np.exp(-.5*x**2/vg)
        d["slope"]+=np.exp(-.5*y**2/vh)
        d["added-drift"]+=np.exp(-.5*(quad+broad*x*x)/det_d)
        # A broad independent zero-centered clock prior replaces the historical level errors.
        var0=vg-bw[0]**2+RATE_BIAS_SD**2
        det0=var0*vh-cross**2
        d["one-ppm"]+=np.exp(-.5*(vh*rg*rg-2*cross*rg*y+var0*y*y)/det0)
    d[key]/=(len(cal)*np.sqrt(det))
    if not prior_only:
        d["rate"]/=len(cal)*np.sqrt(vg)
        d["slope"]/=len(cal)*np.sqrt(vh)
        d["added-drift"]/=len(cal)*np.sqrt(det_d)
        d["one-ppm"]/=len(cal)*np.sqrt(det0)
        d["horizon"]=np.ones(len(g))
    return d


def regions(density,areas,roof_density):
    ix=np.argsort(-density)
    ranked=density[ix]
    cell=areas[ix]
    cdf=np.cumsum(ranked*cell); mass=cdf[-1]
    assert mass>0
    cdf/=mass
    area=np.cumsum(cell)
    xp,fp=np.r_[0,cdf],np.r_[0,area]
    result={}
    for frac in (.5,.9):
        j=np.searchsorted(cdf,frac)
        near=int(100*frac)
        result[f"area{near}_km2"]=float(np.interp(frac,xp,fp))
        result[f"covers{near}"]=int(roof_density>=ranked[j])
    result["mass_above_true_site"]=float(np.sum(density[density>roof_density]*areas[density>roof_density])/mass)
    # A small lookup table lets an independent donor split calibrate a region size.
    for pct in (.9,.91,.92,.93,.94,.95,.96,.97,.98,.985,.99,.995,.998,.999,.9995,.9999,1.):
        result[f"a{round(pct*10000)}"]=float(np.interp(pct,xp,fp))
    return result, mass


def run_case(i):
    assert orbits["case"][i]==i
    measure=np.array([orbits["true_range_rate_mps"][i],orbits["true_range_accel_mps2"][i]])+errors[i]
    site_r,site_up=surface(orbits["true_site_lat_deg"][i],orbits["true_site_lon_deg"][i])
    np.testing.assert_allclose(site_r,orbits["true_site_ecef_m"][i],atol=.03)
    records=[]
    for prefix in ("measured","prior"):
        p,v,a=[orbits[f"{prefix}_{c}"][i] for c in ("p","v","a")]
        if not np.isfinite(p).all(): continue
        ids=np.flatnonzero(grid.up@p>grid.tangent)
        fields=estimates(grid.r[ids],measure,p,v,a,prefix=="prior")
        # Score at the generated coordinate only after fixing the global field.
        visible=float(site_up@(p-site_r))>=0
        point=estimates(site_r[None,:],measure,p,v,a,prefix=="prior")
        if prefix=="measured":
            counts=count_at[orbits["time_ns"][i]]
            ilat,ilon=np.unravel_index(ids,grid.shape)
            fields["selection-aware"]=fields["both"]/counts(np.column_stack((grid.lat[ilat],grid.lon[ilon])))
            point["selection-aware"]=point["both"]/counts([[orbits["true_site_lat_deg"][i],orbits["true_site_lon_deg"][i]]])
        for method,density in fields.items():
            value=float(point[method][0]) if visible else 0.
            result,mass=regions(density,grid.area[ids],value)
            if method=="horizon":
                result["covers50"]=result["covers90"]=""
            records.append(dict(case=i,method=method,elevation_deg=float(orbits["elevation_deg"][i]),
                                error_donor=donors[i],measured_rate=measure[0],measured_accel=measure[1],horizon_covers=int(visible),**result))
    return records


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--step",type=float,default=.25)
    p.add_argument("--subset",action="store_true")
    p.add_argument("--workers",type=int,default=3)
    args=p.parse_args()
    ids=list(range(0,256,16 if args.subset else 1))
    prepare(args.step)
    with ThreadPoolExecutor(args.workers) as pool:
        rows=[r for group in pool.map(run_case,ids) for r in group]
    write(OUT/f"maps-{args.step:g}.csv",rows)
    print(f"{len(rows)} case/method rows across {len(ids)} distinct sites",flush=True)
