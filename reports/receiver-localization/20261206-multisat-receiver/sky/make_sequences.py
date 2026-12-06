"""Generate matched, causal 1–16 satellite sequences for the original 256 Earth sites."""
import argparse
import csv
import gzip
import json
from pathlib import Path
import sys

import numpy as np

OUT = Path(__file__).resolve().parent
EARLIER = OUT.parents[1] / "20261206-single-second-receiver/global256"
sys.path.insert(0, str(EARLIER))
import make_orbits as original

SEED = 26120616
N = 16
HALF = 500_000_000
S = 1_000_000_000


def catalog_block(source, start, stop_s):
    cat, lines = original.catalog(source["source_file"], source["source_sha256"])
    epochs = np.array(cat.element_epoch_utc_ns())
    numbers = np.array(cat.satellite_numbers, dtype=np.int32)
    named = np.array([s.startswith("STARLINK-") and s[9:].isdigit() for s in cat.names])
    indices = np.flatnonzero(named & (epochs >= start - 3 * original.DAY)
                             & (epochs < start + stop_s * S))
    if not len(indices):
        raise ValueError("The selected historical catalog has no eligible Starlink elements within 72 hours of the requested time.")
    # Use actual SGP4 knots at start, midpoint, and end of every possible capture.
    times = start + HALF * np.arange(-1, 2*stop_s+2, dtype=np.int64)
    grid = original.SamplingGrid(tuple(map(int, times)), 1, .5)
    field = original.propagate_grid(cat, grid, indices=tuple(map(int, indices)))
    angle = original.greenwich_mean_sidereal_time_rad(*original.julian_day_from_utc_ns(times))
    p,v = original.teme_to_ecef(field.position_teme_km,field.velocity_teme_km_s,angle)
    p *= 1000
    v *= 1000
    return cat, lines, indices, epochs[indices], numbers[indices], times, p, v, field.error_code


def select_at(kn, p, valid, site, normal):
    mid=p[:,kn]
    radius=np.linalg.norm(mid,axis=1)
    e2=original.WGS84_ECCENTRICITY_SQUARED
    surface=6378137./np.sqrt(1+(e2/(1-e2))*(mid[:,2]/radius)**2)
    altitude=radius-surface
    vis=np.flatnonzero(valid & (altitude>225_000) & (altitude<850_000)
                       & ((mid-site)@normal>0))
    return vis


def base_times(first_times,repeat):
    if not repeat:
        return first_times.copy()
    epochs, index = np.unique(first_times,return_inverse=True)
    # Each within-epoch slot receives a random permutation of the 15 alternative
    # epoch offsets. Each site has eight different epochs including its original.
    # Within any repeat, exactly 16 sites are allocated to each epoch.
    offsets_rng=np.random.default_rng(26317614)
    offsets=np.stack([offsets_rng.permutation(np.arange(1,16)) for _ in range(16)])
    slots=np.empty_like(index)
    for ep in range(16):
        slots[index==ep]=np.arange(16)
    return epochs[(index+offsets[slots,repeat-1])%16]


def main(repeat):
    with np.load(EARLIER/"orbits.npz") as archive:
        first={k:archive[k] for k in archive.files}
    sources=original.read(EARLIER/"orbit-sources.csv")
    donors=original.read(EARLIER/"development-state-errors-rtn.csv")
    coeffs=np.array([[float(r[k]) for k in ("dr_m","dt_m","dn_m","dvr_mps","dvt_mps","dvn_mps")] for r in donors]).reshape(-1,2,3)
    seed=SEED if repeat==0 else [SEED,repeat]
    gap_rng, sat_rng, err_rng=[np.random.default_rng(s) for s in np.random.SeedSequence(seed).spawn(3)]
    elapsed=np.column_stack((np.zeros(256,dtype=np.int64),gap_rng.integers(1,6,size=(256,N-1)).cumsum(1)))
    starts=base_times(first["time_ns"],repeat)
    times=starts[:,None]+elapsed*S
    donor=err_rng.integers(len(coeffs),size=elapsed.shape)
    if not repeat:
        donor[:,0]=first["development_row"]
    suffix=f"-{repeat}" if repeat else ""
    output={k:first[k] for k in ("case","true_site_lat_deg","true_site_lon_deg","true_site_ecef_m")}
    output.update(time_ns=times,development_row=donor)
    vectors=("true_p","true_v","true_a","measured_p","measured_v","measured_a")
    scalars=("range_m","elevation_deg","true_range_rate_mps","true_range_accel_mps2","true_start_rate_mps","true_end_rate_mps")
    output.update({k:np.empty((256,N,3)) for k in vectors})
    output.update({k:np.empty((256,N)) for k in scalars})
    output.update({k:np.empty((256,N),np.int64) for k in ("norad","visible_count","eligible_unselected_count","element_epoch_ns")})
    visible_lists=[None]*(256*N)
    observations=[]
    unique_tle={}
    max_rate_check=0.
    for start in np.unique(starts):
        cases=np.flatnonzero(starts==start)
        source_indices=np.flatnonzero(first["time_ns"]==start)
        sample=sources[source_indices[0]]
        assert all(sources[i]["source_sha256"]==sample["source_sha256"] for i in source_indices)
        assert int(sample["source_received_ns"]) < start-HALF
        cat,lines,indices,epochs,numbers,knots,p,v,code=catalog_block(
            sample,start,int(elapsed[cases].max()))
        referenced=set()
        for i in cases:
            site=first["true_site_ecef_m"][i]
            lat,lon=np.deg2rad((first["true_site_lat_deg"][i],first["true_site_lon_deg"][i]))
            normal=np.array([np.cos(lat)*np.cos(lon),np.cos(lat)*np.sin(lon),np.sin(lat)])
            used=set()
            for k,ns in enumerate(times[i]):
                kn=int(2*elapsed[i,k]+1)
                assert knots[kn]==ns
                valid=np.all(code[:,kn-1:kn+2]==0,axis=1)&(epochs<ns-HALF)&(epochs>ns-3*original.DAY)
                visible=select_at(kn,p,valid,site,normal)
                avail=visible[~np.isin(visible,list(used))] if used else visible
                if k==0 and not repeat:
                    switches=avail[numbers[avail]==first["norad"][i]]
                    assert len(switches)==1
                    j=switches[0]
                else:
                    j=sat_rng.choice(avail)
                assert j not in used and j in visible
                used.add(j)
                visible_lists[i*N+k]=numbers[visible]
                referenced.update(visible)
                q0,q,q1=p[j,kn-1:kn+2]
                v0,qd,v1=v[j,kn-1:kn+2]
                a=v1-v0
                g,h=original.rate(site,q,qd,a)
                g0=original.rate(site,q0,v0,a)[0]
                g1=original.rate(site,q1,v1,a)[0]
                max_rate_check=max(max_rate_check,abs(g1-g0-h))
                error=coeffs[donor[i,k]]@original.rtn(q,qd).T
                op,ov=q+error[0],qd+error[1]
                distance=np.linalg.norm(q-site)
                elevation=np.rad2deg(np.arcsin((q-site)@normal/distance))
                for key,value in zip(vectors,(q,qd,a,op,ov,original.grav(op,ov)),strict=True):
                    output[key][i,k]=value
                for key,value in zip(scalars,(distance,elevation,g,h,g0,g1),strict=True):
                    output[key][i,k]=value
                for key,value in (("norad",numbers[j]),("visible_count",len(visible)),("eligible_unselected_count",len(avail)),("element_epoch_ns",epochs[j])):
                    output[key][i,k]=value
                observations.append(dict(case=int(i),observation=k+1,midpoint_ns=int(ns),elapsed_s=int(elapsed[i,k]),
                    latitude_deg=first["true_site_lat_deg"][i],longitude_deg=first["true_site_lon_deg"][i],
                    visible=len(visible),available_unused=len(avail),chosen_norad=int(numbers[j]),name=cat.names[indices[j]],
                    elevation_deg=elevation,element_epoch_ns=int(epochs[j]),catalog_digest=sample["source_sha256"],
                    catalog_received_ns=sample["source_received_ns"],state_error_donor=donors[donor[i,k]]["recording"]))
        for j in referenced:
            ix=indices[j]
            key=(sample["source_sha256"],int(numbers[j]))
            unique_tle[key]=(cat.names[ix],lines[3*ix+1],lines[3*ix+2])
        print("source epoch",int(start),"complete",flush=True)
    # The very same receiver and noiseless/noisy satellite states start each legacy case.
    if not repeat:
        for key in (*vectors,*scalars,"visible_count","norad","time_ns","development_row"):
            np.testing.assert_allclose(output[key][:,0],first[key],atol=1.e-7,rtol=0)
    assert all(len(set(x))==N for x in output["norad"])
    assert output["elevation_deg"].min()>0
    assert max_rate_check<.01
    np.savez_compressed(OUT/f"sequences{suffix}.npz",**output)
    offsets=np.r_[0,np.cumsum([len(r) for r in visible_lists])]
    assert np.array_equal(np.diff(offsets),output["visible_count"].ravel())
    np.savez_compressed(OUT/f"visibility{suffix}.npz",offsets=offsets,norad=np.concatenate(visible_lists))
    original.write(OUT/f"emissions{suffix}.csv",sorted(observations,key=lambda row:(row["case"],row["observation"])))
    with gzip.open(OUT/f"visible-elements{suffix}.csv.gz","wt",newline="") as f:
        writer=csv.writer(f);writer.writerow(["catalog_digest","norad","name","line1","line2"])
        writer.writerows((digest,num,*tle) for (digest,num),tle in sorted(unique_tle.items()))
    percentile=lambda x:np.quantile(x,[0,.5,1]).tolist()
    summary=dict(seed=seed,repeat=repeat,sites=256,events=len(observations),unique_satellites=len(np.unique(output["norad"])),
        visible_number_min_median_max=percentile(output["visible_count"]),elapsed_s_min_median_max=percentile(elapsed[:,-1]),
        elevation_deg_min_median_max=percentile(output["elevation_deg"]),elapsed_prefix_median_s={n:float(np.median(elapsed[:,n-1])) for n in (1,2,4,8,16)},
        zero_repeated_satellites_per_case=True,first_state_max_abs_tolerance=1e-7 if not repeat else None,
        max_linearized_accel_check_mps2=max_rate_check,
        position_error_m_p50_p90=np.quantile(np.linalg.norm(output["measured_p"]-output["true_p"],axis=2),[.5,.9]).tolist(),
        velocity_error_mps_p50_p90=np.quantile(np.linalg.norm(output["measured_v"]-output["true_v"],axis=2),[.5,.9]).tolist(),
        unique_visible_elements=len(unique_tle),visibility_records=len(offsets)-1)
    (OUT/f"summary{suffix}.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary,indent=2),flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat",type=int,choices=range(8),default=0)
    main(parser.parse_args().repeat)
