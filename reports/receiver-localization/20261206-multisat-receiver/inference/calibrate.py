"""Site-separated calibration of primary shared-clock highest-density region coverage."""
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import json

import numpy as np

from run import EARLIER, Globe, HERE, NOBS, ROOT, evaluate, state_rows, surface

NOMINAL=.90
SEED=261206231


def selected_sites():
    salt="fullsamp07-multisat-hpd-site-split-v1"
    order=sorted(range(256),key=lambda i:hashlib.sha256(f"{salt}/{i}".encode()).digest())
    return set(order[:128])


class Distribution:
    def __init__(self, log_density, area):
        finite=np.isfinite(log_density)
        ix=np.argsort(-log_density[finite])
        self.ll=log_density[finite][ix]
        self.area=area[finite][ix]
        w=np.exp(self.ll-self.ll[0])*self.area
        self.mass=np.cumsum(w)/w.sum()
        self.mass[-1]=1.
        self.cell_area=np.cumsum(self.area)

    def rank(self, truth_score, tie_fraction):
        # The actual site is a continuous point; its score is evaluated directly.
        if not np.isfinite(truth_score):
            return np.inf
        lo,hi=np.searchsorted(-self.ll,-truth_score,side="left"),np.searchsorted(-self.ll,-truth_score,side="right")
        above=self.mass[lo-1] if lo else 0.
        through=self.mass[hi-1] if hi else 0.
        return min(1.,above+tie_fraction*(through-above))

    def region(self, requested_mass, truth_score, tie_fraction):
        i=min(len(self.mass)-1,int(np.searchsorted(self.mass,requested_mass)))
        threshold=self.ll[i]
        lo,hi=np.searchsorted(-self.ll,-threshold,side="left"),np.searchsorted(-self.ll,-threshold,side="right")
        previous_mass=self.mass[lo-1] if lo else 0.
        mass_inside=self.mass[hi-1]-previous_mass
        frac=np.clip((requested_mass-previous_mass)/mass_inside,0.,1.) if mass_inside else 0.
        area_above=self.cell_area[lo-1] if lo else 0.
        contour_area=area_above+frac*(self.cell_area[hi-1]-area_above)
        covered=(truth_score>threshold) or (truth_score==threshold and tie_fraction<frac)
        return float(contour_area),int(covered)


def site_records(d,noise,case,donors):
    t=(d["time_ns"][case]-d["time_ns"][case,0])*1.e-9
    y=np.column_stack((d["true_range_rate_mps"][case],d["true_range_accel_mps2"][case]))
    drift=noise["shared_drift_mps2"][case]
    y+=np.column_stack((noise["shared_bias_mps"][case]+t*drift,np.full(16,drift)))
    y+=noise["eps"][case]-noise["calibration_centered_errors"].mean(axis=0)
    return state_rows(d["measured_p"][case],d["measured_v"][case],y,t,donors)


def score_replicate(args):
    repeat,training,cutoffs=args
    selected=selected_sites()
    suffix=f"-{repeat}" if repeat else ""
    with np.load(ROOT/"sky"/f"sequences{suffix}.npz") as f:
        d=dict(f)
    with np.load(ROOT/"noise"/f"noise{suffix}.npz") as f:
        noise=dict(f)
    donors=np.genfromtxt(EARLIER/"global256/development-state-errors-rtn.csv",
                         delimiter=",",skip_header=1,usecols=range(2,8))
    rf=np.ascontiguousarray(noise["sample_covariance"])
    sb,sd=map(float,(noise["bias_sd_mps"],noise["drift_sd_mps2"]))
    globe=Globe(.25)
    reference={}
    with (HERE/f"repeat{repeat}.csv").open() as f:
        for row in csv.DictReader(f):
            reference[int(row["case"]),int(row["n"])]=row
    out=[]
    for case in range(256):
        if (case in selected)!=training:
            continue
        states=site_records(d,noise,case,donors)
        grid,area=globe.candidates(states)
        scores=evaluate(grid,states,rf,sb,sd,False)
        distributions=[Distribution(column,area) for column in scores.T]
        # Use the hidden site only after the full estimated density is frozen.
        site=surface([d["true_site_lat_deg"][case]],[d["true_site_lon_deg"][case]])
        truth=evaluate(site,states,rf,sb,sd,False)[0]
        for n,dist,ll in zip(NOBS,distributions,truth,strict=True):
            # Reproducible random rank within an exact density plateau, independent of coordinates.
            u=np.random.default_rng([SEED,repeat,case,n]).uniform()
            rank=dist.rank(ll,u)
            area0,cov0=dist.region(NOMINAL,ll,u)
            base=reference[case,n]
            np.testing.assert_allclose(area0,float(base["area90_km2"]),rtol=1e-8,atol=1e-6)
            expected=float(base["covered90"])
            if expected==0. or expected==1.:
                assert cov0==expected
            alpha=cutoffs.get(n,NOMINAL)
            area1,cov1=dist.region(alpha,ll,u)
            out.append(dict(case=case,repeat=repeat,n=n,
                            split="calibration" if training else "held-out",supported=int(np.isfinite(ll)),
                            hpd_mass_rank=min(rank,1.),mass90=NOMINAL,area90_km2=area0,covered90=cov0,
                            calibrated_mass=alpha if not training else None,
                            calibrated_area_km2=area1 if not training else None,
                            calibrated_covered=cov1 if not training else None))
    return out


def get_cutoff(rows,n):
    ranks=[r["hpd_mass_rank"] if r["supported"] else np.inf for r in rows if r["n"]==n]
    # Smallest order statistic reaching 90% of the equal-weight calibration mass.
    cut=float(np.sort(ranks)[int(np.ceil(NOMINAL*len(ranks)))-1])
    if not np.isfinite(cut):
        raise ValueError("Too much zero-support truth to reach the calibration target.")
    # An off-grid truth between two adjacent densities enters the HPD set just
    # above the grid mass with greater density. Include the order statistic itself.
    return float(np.nextafter(cut,1.))


def pool_stage(executor,training,cutoffs):
    jobs=[(i,training,cutoffs) for i in range(8)]
    return [r for batch in executor.map(score_replicate,jobs) for r in batch]


def summarize(rows,n,cutoff,draws):
    valid=sorted((r for r in rows if r["n"]==n and r["split"]=="held-out"),key=lambda r:(r["case"],r["repeat"]))
    train=sorted((r for r in rows if r["n"]==n and r["split"]=="calibration"),key=lambda r:(r["case"],r["repeat"]))
    arr=lambda key:np.array([r[key] for r in valid],dtype=float)
    base,clb=arr("covered90"),arr("calibrated_covered")
    ratio=arr("calibrated_area_km2")/arr("area90_km2")
    base_sites,cal_sites=base.reshape(128,8).mean(1),clb.reshape(128,8).mean(1)
    ci=lambda x:np.quantile(x,[.025,.975]).tolist()
    return dict(n=n,cutoff=cutoff,train_sites=128,held_sites=128,held_sequences=len(valid),
                train_coverage90=np.mean([r["covered90"] for r in train]),
                held_coverage90=base.mean(),held_coverage90_site_bootstrap_95=ci(base_sites[draws].mean(1)),
                held_calibrated_coverage=clb.mean(),held_calibrated_site_bootstrap_95=ci(cal_sites[draws].mean(1)),
                held_coverage_difference_site_bootstrap_95=ci((cal_sites-base_sites)[draws].mean(1)),
                held_median_area90_km2=np.median(arr("area90_km2")),
                held_median_calibrated_area_km2=np.median(arr("calibrated_area_km2")),
                held_area_ratio_p10_p50_p90=np.quantile(ratio,[.1,.5,.9]).tolist(),
                train_zero_support=sum(1-r["supported"] for r in train),
                held_zero_support=int(len(valid)-arr("supported").sum()))


def main():
    with ThreadPoolExecutor(max_workers=8) as executor:
        train=pool_stage(executor,True,{})
        cutoffs={n:get_cutoff(train,n) for n in NOBS}
        valid=pool_stage(executor,False,cutoffs)
    rows=sorted(train+valid,key=lambda r:(r["case"],r["repeat"],r["n"]))
    with (HERE/"calibration-ranks.csv").open("w") as f:
        w=csv.DictWriter(f,fieldnames=rows[0].keys());w.writeheader();w.writerows(rows)
    draws=np.random.default_rng(SEED).integers(128,size=(5000,128))
    metrics=[summarize(rows,n,cutoffs[n],draws) for n in NOBS]
    data=dict(degrees=.25,site_split_salt="fullsamp07-multisat-hpd-site-split-v1",
              calibration_site_ids=sorted(selected_sites()),summary=metrics)
    (HERE/"calibration.json").write_text(json.dumps(data,indent=2)+"\n")
    md=["# Site-held calibration of receiver regions","",
        "The 256 sites were split by a deterministic SHA-256 ordering of case IDs before any truth ranks were calculated. All eight sequences at each site stay together. At each observation count the 128 calibration sites supplied 1,024 ranks. Each rank is the model probability in cells with greater density than the true location, evaluated at the continuous true coordinate after the search. The cutoff includes order statistic 922 of 1,024, the smallest number of calibration ranks reaching 90%. The table scores those five fixed cutoffs on the other 128 sites (1,024 sequences). The calibration changes the area reported around the original location estimate.","",
        "| Satellites | Calibrated mass | Held coverage at 90% mass | Held calibrated coverage (95% site bootstrap) | Median 90% area (km²) | Median calibrated area (km²) | Median paired area multiple |",
        "|---:|---:|---:|---:|---:|---:|---:|"]
    for r in metrics:
        lo,hi=r["held_calibrated_site_bootstrap_95"]
        md.append(f"| {r['n']} | {r['cutoff']:.3%} | {r['held_coverage90']:.1%} | {r['held_calibrated_coverage']:.1%} ({lo:.1%}–{hi:.1%}) | {r['held_median_area90_km2']:,.0f} | {r['held_median_calibrated_area_km2']:,.0f} | {r['held_area_ratio_p10_p50_p90'][1]:.2f}× |")
    md.extend(["","The audit reproduced all 10,240 original nominal-region areas and coverage indicators on the same 0.25° surface grid. Each interval resamples the 128 held sites with replacement 5,000 times, carrying all eight realizations at a site together and conditioning on the chosen cutoffs. Coverage describes these simulations, catalog epochs, error donors and the shared-clock method. The same finite residual libraries recur in both sets. A regional guarantee, an individual-site guarantee, or an external-world confidence level would require independent observations at those levels.","",
               "[Machine-readable summary](calibration.json) · [Every rank and area](calibration-ranks.csv) · [Reproduce](calibrate.py)"])
    (HERE/"CALIBRATION.md").write_text("\n".join(md)+"\n")
    print("\n".join(md),flush=True)


if __name__=="__main__":
    main()
