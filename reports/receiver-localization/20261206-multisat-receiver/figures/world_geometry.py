"""Historical, local east/north information map, independent of the global inversion."""
import json
import sys
from pathlib import Path

import numpy as np
from scipy.stats import chi2

HERE = Path(__file__).resolve().parent
STUDY = HERE.parent
OLD = STUDY.parent / "20261206-single-second-receiver" / "global256"
sys.path[:0] = [str(OLD), str(OLD.parent)]
from make_orbits import propagate, read, rate
from map_receiver import surface

COUNTS = np.array([1, 2, 4, 8, 16])
STEP = 5
DRAWS = 48
SEED = 91420421


def gradients(site, p, v, a):
    q = p-site
    distance = np.linalg.norm(q, axis=1, keepdims=True)
    u = q / distance
    g = (u*v).sum(1, keepdims=True)
    transverse = v-g*u
    a_perp = a-u*(u*a).sum(1, keepdims=True)
    grad_g = -transverse/distance
    grad_h = -a_perp/distance + (2*g*transverse+(transverse**2).sum(1, keepdims=True)*u)/distance**2
    return grad_g, grad_h


def sample_indices(rng, visible):
    # One random ordering per draw, truncated after the first 16 satellites.
    keys = rng.random((DRAWS, visible))
    ix = np.argpartition(keys, 15, axis=1)[:, :16]
    order = np.argsort(np.take_along_axis(keys, ix, axis=1), axis=1)
    return np.take_along_axis(ix, order, axis=1)


def performance(g, h, ix, times, cov_inv, bias_sd, drift_sd):
    # Accumulate information on E, N, common bias, and common drift.
    H = np.zeros((*ix.shape, 2, 4))
    H[:, :, 0, :2] = g[ix]
    H[:, :, 1, :2] = h[ix]
    H[:, :, 0, 2] = H[:, :, 1, 3] = 1.
    H[:, :, 0, 3] = times
    info = np.cumsum(H.swapaxes(-1,-2) @ cov_inv @ H, axis=1)[:, COUNTS-1]
    info[:, :, 2, 2] += 1/bias_sd**2
    info[:, :, 3, 3] += 1/drift_sd**2
    nuisance = info[:, :, 2:, 2:]
    cross = info[:, :, :2, 2:]
    loc = info[:, :, :2, :2] - cross @ np.linalg.solve(nuisance, cross.swapaxes(-1,-2))
    det = np.linalg.det(loc)
    # Radius of an equal-area circle for the 90% tangent-plane confidence ellipse.
    return np.sqrt(chi90) / (np.maximum(det, np.finfo(float).tiny)**.25) / 1000


chi90 = chi2.ppf(.90, 2)


def main():
    stats = json.loads((STUDY / "noise/summary.json").read_text())
    base = np.array(stats["sample_covariance"])
    with np.load(OLD/"orbits.npz") as z:
        times = z["time_ns"]
        # Pooled projection of development-state perturbations on the previous design.
        projected = np.array([rate(s, p, v, a) for s, p, v, a in zip(
            z["true_site_ecef_m"], z["measured_p"], z["measured_v"], z["measured_a"], strict=True)])
        reference = np.column_stack((z["true_range_rate_mps"], z["true_range_accel_mps2"]))
        state_cov = np.cov(projected.T-reference.T)
    W = np.linalg.inv(base+state_cov)
    bias_sd, drift_sd = stats["bias_sd_mps"], stats["drift_sd_mps2"]
    lat, lon = np.arange(-90+STEP/2,90,STEP), np.arange(-180+STEP/2,180,STEP)
    r, up = surface(lat[:,None], lon[None,:])
    r, up = r.reshape(-1,3), up.reshape(-1,3)
    angles = np.tile(np.deg2rad(lon),len(lat))
    east = np.column_stack((-np.sin(angles),np.cos(angles),np.zeros_like(angles)))
    north = np.cross(up,east)
    times_unique = np.unique(times)
    values = np.empty((len(times_unique),len(r),DRAWS,len(COUNTS)),np.float32)
    doc = read(OLD/"orbit-sources.csv")
    worst_gradient_discrepancy = 0.
    rng = np.random.default_rng(SEED)
    for i,t in enumerate(times_unique):
        source = doc[np.flatnonzero(times==t)[0]]
        ref = dict(file=source["source_file"],catalog_sha256=source["source_sha256"])
        _,_,p,v,valid,_ = propagate(ref,t)
        a,v,p = v[valid,2]-v[valid,0],v[valid,1],p[valid,1]
        for low in range(0,len(r),64):
            vis = up[low:low+64]@p.T > (up[low:low+64]*r[low:low+64]).sum(1)[:,None]
            for j,mask in enumerate(vis,low):
                iz = np.flatnonzero(mask)
                assert len(iz)>=max(COUNTS)
                g,h = gradients(r[j],p[iz],v[iz],a[iz])
                basis = np.column_stack([east[j],north[j]])
                g,h = g@basis,h@basis
                if j==0:
                    sid = iz[0]
                    for d,vec in enumerate(basis.T):
                        fplus = rate(r[j]+vec,p[sid],v[sid],a[sid])
                        fminus = rate(r[j]-vec,p[sid],v[sid],a[sid])
                        fd = (np.array(fplus)-fminus)/2
                        analytic = np.array([g[0,d],h[0,d]])
                        worst_gradient_discrepancy = max(worst_gradient_discrepancy,max(abs(fd-analytic)))
                ix=sample_indices(rng,len(iz))
                steps = rng.integers(1,6,(DRAWS,15))
                span = np.column_stack((np.zeros(DRAWS),np.cumsum(steps,axis=1)))
                values[i,j] = performance(g,h,ix,span,W,bias_sd,drift_sd)
        print(f"World geometry: epoch {i+1}/{len(times_unique)}", flush=True)
    assert worst_gradient_discrepancy < 1e-8
    assert np.isfinite(values).all()
    def levels(data):
        return np.percentile(data,[10,50,90],axis=(0,2)).reshape(3,len(lat),len(lon),len(COUNTS))
    q = levels(values)
    even,odd=levels(values[::2])[1],levels(values[1::2])[1]
    # Area-weighted summary for an approximately uniform-on-Earth location.
    weights=np.cos(np.deg2rad(lat))[:,None]*np.ones((1,len(lon)))
    def weighted_distribution(x):
        out=[]
        for m in range(len(COUNTS)):
            vals=x[:,:,m].ravel()
            idx=np.argsort(vals)
            cum=np.cumsum(weights.ravel()[idx])
            out.append(np.interp([.1,.5,.9],cum/cum[-1],vals[idx]).tolist())
        return out
    np.savez_compressed(HERE/"world-geometry.npz",lat=lat,lon=lon,n=COUNTS,
                        quantile=[.1,.5,.9],radius_km=q,even_radius_km=even,odd_radius_km=odd,time_ns=times_unique)
    result = dict(grid_centers=len(r),degrees_per_cell=STEP,epochs=len(times_unique),draws_per_epoch_cell=DRAWS,
                  sequences_per_cell=len(times_unique)*DRAWS,counts=COUNTS.tolist(),
                  weighted_cell_median_radius_p10_p50_p90_km=weighted_distribution(q[1]),
                  weighted_epoch_half_ratio_p10_p50_p90=weighted_distribution(even/odd),
                  calibration_timing_covariance=base.tolist(),pooled_projected_state_covariance=state_cov.tolist(),
                  finite_difference_max_abs_error=worst_gradient_discrepancy,clock_bias_sd_mps=bias_sd,clock_drift_sd_mps2=drift_sd,seed=SEED,
                  definition="Median over historical epochs and satellite draws of equal-area radius for nominal 90% local east/north Fisher ellipse. Fixed true geometry per epoch, 1-5 s gaps enter the common clock model. No visibility likelihood, beam scheduling, global mode selection, or empirical HPD coverage implied.")
    (HERE/"world-geometry.json").write_text(json.dumps(result,indent=2)+"\n")


if __name__ == "__main__":
    main()
