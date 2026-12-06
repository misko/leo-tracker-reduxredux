"""Independent, area-uniform receiver sites and visible catalog orbits for a one-second test."""
import csv
import hashlib
import json
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
import sys

import numpy as np

HERE=Path(__file__).resolve().parent
STUDY=HERE.parent
RESEARCH=STUDY.parent
SRC=RESEARCH.parents[1] / "src"
sys.path.insert(0,str(SRC))
from leo.sky.frames import (julian_day_from_utc_ns,greenwich_mean_sidereal_time_rad,teme_to_ecef,
                            geodetic_to_ecef_km,EARTH_ROTATION_RATE_RAD_S,WGS84_ECCENTRICITY_SQUARED)
from leo.sky.propagation import parse_element_sets,propagate_grid
from leo.sky.sampling import SamplingGrid

DAY=int(86400e9)
SEED=62140511


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def write(path,rows):
    with path.open("w") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def equal_sites(rng,n):
    # For ellipsoid area dA/d(sin(lat)) is proportional to (1-e²sin²(lat))^-2.
    e=np.sqrt(WGS84_ECCENTRICITY_SQUARED)
    primitive=lambda u:(u/(1-e**2*u*u)+np.arctanh(e*u)/e)/2
    area_coord=rng.uniform(-primitive(1.),primitive(1.),n)
    lo=np.full(n,-1.);hi=np.full(n,1.)
    for _ in range(54):
        u=(lo+hi)/2
        lo,hi=np.where(primitive(u)<area_coord,u,lo),np.where(primitive(u)<area_coord,hi,u)
    lat=np.rad2deg(np.arcsin((lo+hi)/2));lon=rng.uniform(-180.,180.,n)
    site=np.array([geodetic_to_ecef_km(x,y,0.) for x,y in zip(lat,lon)])*1e3
    phi,lam=np.deg2rad(lat),np.deg2rad(lon)
    up=np.array([np.cos(phi)*np.cos(lam),np.cos(phi)*np.sin(lam),np.sin(phi)]).T
    return lat,lon,site,up


def rtn(pos,vel):
    rad=pos/np.linalg.norm(pos)
    normal=np.cross(pos,vel+np.cross([0.,0.,EARTH_ROTATION_RATE_RAD_S],pos))
    normal/=np.linalg.norm(normal)
    return np.column_stack([rad,np.cross(normal,rad),normal])


def development_errors():
    rows=read(STUDY/"blind-state/development/diagnostics.csv")
    errors, data=[],[]
    xyz=lambda keys,r:np.array([float(r[k]) for k in keys])
    for r in rows:
        label=r["recording"]+f"-c{int(r['clock']):02d}.csv"
        truth=read(RESEARCH/"20261205-fullsamp07-causal/frames/parts"/label)
        near=min(truth,key=lambda e:abs(float(e["time_s"])-.5))
        p=xyz([f"truth_{j}_m" for j in "xyz"],near)
        v=xyz([f"truth_v{j}_mps" for j in "xyz"],near)
        basis=rtn(p,v)
        error=np.stack([xyz([f"d{j}_m" for j in "xyz"],r)@basis,
                        xyz([f"dv{j}_mps" for j in "xyz"],r)@basis])
        errors.append(error)
        data.append(dict(recording=r["recording"],clock=r["clock"],
                         **dict(zip(("dr_m","dt_m","dn_m","dvr_mps","dvt_mps","dvn_mps"),error.ravel()))))
    write(HERE/"development-state-errors-rtn.csv",data)
    return np.array(errors)


@lru_cache(maxsize=2)
def catalog(path,digest):
    raw=Path(path).read_bytes()
    assert hashlib.sha256(raw).hexdigest()==digest
    cat=parse_element_sets(raw.decode("ascii"))
    assert len(set(cat.satellite_numbers))==len(cat.satellite_numbers)
    lines=raw.decode("ascii").splitlines()
    assert len(lines)==3*len(cat.satellites)
    return cat,lines


def propagate(ref,ns):
    cat,lines=catalog(ref["file"],ref["catalog_sha256"])
    times=ns+np.array([-500_000_000,0,500_000_000])
    times_grid=SamplingGrid(tuple(map(int,times)),1,.5)
    field=propagate_grid(cat,times_grid)
    gmst=greenwich_mean_sidereal_time_rad(*julian_day_from_utc_ns(times))
    p,v=teme_to_ecef(field.position_teme_km,field.velocity_teme_km_s,gmst)
    p*=1000;v*=1000
    epochs=np.array(cat.element_epoch_utc_ns())
    use=field.usable & (epochs<times[0]) & (epochs>ns-3*DAY)
    use &= np.array([s.startswith("STARLINK-") and s[9:].isdigit() for s in cat.names])
    # Approximate geodetic height gate (WGS84 ellipsoid radius at the geocentric latitude).
    p0=p[:,1];rad=np.linalg.norm(p0,axis=1)
    e2=WGS84_ECCENTRICITY_SQUARED
    surface=6378137./np.sqrt(1+(e2/(1-e2))*(p0[:,2]/rad)**2)
    use &= (rad-surface>225_000.)&(rad-surface<850_000.)
    return cat,lines,p,v,use,epochs


def grav(p,v):
    omega=np.array([0.,0.,EARTH_ROTATION_RATE_RAD_S])
    return -3.986004418e14*p/(p@p)**1.5-2*np.cross(omega,v)-np.cross(omega,np.cross(omega,p))


def rate(site,p,v,a):
    q=p-site;d=np.linalg.norm(q);n=q/d
    g=n@v
    return g, n@a+((v-g*n)@(v-g*n))/d


def main():
    rng_site,rng_selection,rng_resid=(np.random.default_rng(s) for s in np.random.SeedSequence(SEED).spawn(3))
    lats,lons,sites,ups=equal_sites(rng_site,256)
    residual=development_errors()
    archive=[json.loads(s) for s in (RESEARCH/"20261205-fullsamp07-tle-age/elements/catalogs.jsonl").read_text().splitlines()]
    # Use the historical read-only QNAP mirror; only the pinned archive as known before each epoch.
    refs=[r | dict(file=str(Path("/mnt/qnap01/mouse9911/tle/raw/space-track")/(r["catalog_sha256"]+".tle")))
          for r in archive if r["provider"]=="space-track" and r["archive"]=="qnap"]
    def latest(t):
        return max((r for r in refs if r["earliest_utc_ns"]<t),key=lambda r:r["earliest_utc_ns"])
    trials=[]
    provenance=[]
    start=int(datetime(2026,12,4,0,0,tzinfo=timezone.utc).timestamp())*10**9
    for block in range(16):
        ns=start+block*(3*3600)*10**9
        ref=latest(ns-500_000_000)
        old=latest(ns-DAY)
        cat,lines,p,v,ok,epochs=propagate(ref,ns)
        previous,_,oldp,oldv,oldok,oldepochs=propagate(old,ns)
        index={s:i for i,s in enumerate(previous.satellite_numbers)}
        for i in range(block*16,block*16+16):
            site,up=sites[i],ups[i]
            line=p[:,1]-site
            dot=line@up
            visible=np.flatnonzero(ok & (dot>0))
            j=int(rng_selection.choice(visible))
            distance=np.linalg.norm(line[j])
            elevation=np.rad2deg(np.arcsin(dot[j]/distance))
            number=cat.satellite_numbers[j]
            state=p[j,1];speed=v[j,1];accel=v[j,2]-v[j,0]
            # Use the instantaneous range rate at midpoint and the independent 1-s finite difference for curvature.
            g,h=rate(site,state,speed,accel)
            g0=rate(site,p[j,0],v[j,0],accel)[0];g1=rate(site,p[j,2],v[j,2],accel)[0]
            assert abs((g1-g0)-h)<.01
            sample=int(rng_resid.integers(len(residual)))
            error=residual[sample]@rtn(state,speed).T
            ps,vs=state+error[0],speed+error[1]
            k=index.get(number)
            old_available=k is not None and oldok[k] and oldepochs[k]<epochs[j]
            if old_available:
                op,ov,oa=oldp[k,1],oldv[k,1],oldv[k,2]-oldv[k,0]
            else:
                op=ov=oa=np.full(3,np.nan)
            trials.append(dict(case=i,true_site_lat_deg=lats[i],true_site_lon_deg=lons[i],
                               true_site_ecef_m=site,true_p=state,true_v=speed,true_a=accel,
                               measured_p=ps,measured_v=vs,measured_a=grav(ps,vs),
                               prior_p=op,prior_v=ov,prior_a=oa,prior_available=int(old_available),
                               true_range_rate_mps=g,true_range_accel_mps2=h,
                               true_start_rate_mps=g0,true_end_rate_mps=g1,
                               elevation_deg=elevation,time_ns=ns,norad=number,visible_count=len(visible),
                               range_m=distance,development_row=sample))
            provenance.append(dict(case=i,norad=number,name=cat.names[j],epoch_ns=ns,
                 simulation_element_epoch_ns=int(epochs[j]),source_received_ns=ref["earliest_utc_ns"],
                 source_sha256=ref["catalog_sha256"],source_file=ref["file"],
                 older_source_sha256=old["catalog_sha256"],older_received_ns=old["earliest_utc_ns"],
                 prior_available=int(old_available),older_element_epoch_ns=int(oldepochs[k]) if k is not None else "",
                 line1=lines[3*j+1],line2=lines[3*j+2]))
    pack={k:np.array([r[k] for r in trials]) for k in trials[0]}
    np.savez_compressed(HERE/"orbits.npz",**pack)
    write(HERE/"orbit-sources.csv",provenance)
    convenience=[]
    for r in trials:
        frag={}
        for k,vv in r.items():
            if np.ndim(vv)==0: frag[k]=vv
            else: frag.update({f"{k}_{s}":v0 for s,v0 in zip("xyz",vv)})
        convenience.append(frag)
    write(HERE/"orbits.csv",convenience)
    summary={"seed":SEED,"sites":256,"epochs":16,"unique_satellites":len(set(pack['norad'])),
             "older_pairs":int(pack["prior_available"].sum()),"elevations_0_10_30_60_90":np.histogram(pack["elevation_deg"],[0,10,30,60,90])[0].tolist()}
    for key in ("elevation_deg","range_m","true_range_rate_mps","true_range_accel_mps2","visible_count"):
        summary[key+"_min_median_max"]=np.quantile(pack[key],[0,.5,1]).tolist()
    available=pack["prior_available"].astype(bool)
    for k in ("p","v","a"):
        summary["prior_vs_reference_"+k+"_p50_p90"]=np.quantile(
            np.linalg.norm((pack["prior_"+k]-pack["true_"+k])[available],axis=1),[.5,.9]).tolist()
    (HERE/"orbit-summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary,indent=2),flush=True)


if __name__=="__main__": main()
