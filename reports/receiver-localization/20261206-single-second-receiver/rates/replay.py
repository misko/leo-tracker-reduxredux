"""Refit sealed, site-free timing and carrier data. Calibrate separately on older clocks."""
import csv
import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np


OUT=Path(__file__).resolve().parent
RESEARCH=OUT.parents[1]
REPORTS=Path("/srv/bulk/leo/rooftop-minute/reports")
C_LIGHT=299792458.
EPOCH=.5


def rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def save(name,records):
    with (OUT/name).open("w") as f:
        w=csv.DictWriter(f,fieldnames=list(records[0]));w.writeheader();w.writerows(records)


def dump(obj,name):
    (OUT/name).write_text(json.dumps(obj,indent=2)+"\n")


def sealed(folder,seal,name):
    payload=(folder/name).read_bytes()
    assert hashlib.sha256(payload).hexdigest()==seal[name]
    return json.loads(payload)


def covariance(slots,t,y):
    # Preserve the archived 25-slot cluster design and physical random frame folds.
    # Each slot is a native over-the-air frame opportunity. Arbitrary frame IID SEs
    # would overstate timing precision in a locally correlated clock residual.
    groups,idx=np.unique(slots//25,return_inverse=True)
    x=np.polynomial.polynomial.polyvander((t-EPOCH)/EPOCH,2)
    n=len(groups)
    assert n>=6 and t.min()<EPOCH<t.max()
    g=np.stack([x[idx==j].T@x[idx==j] for j in range(n)])
    rhs=np.stack([x[idx==j].T@y[idx==j] for j in range(n)])
    lo=np.array([min(t[idx==j])<=EPOCH for j in range(n)])
    hi=np.array([max(t[idx==j])>=EPOCH for j in range(n)])
    draw=np.random.default_rng(71781).multinomial(n,np.full(n,1/n),size=500)
    gram=(draw@g.reshape(n,-1)).reshape(-1,3,3)
    valid=(draw@lo>0)&(draw@hi>0)&(np.linalg.cond(gram)<1e9)
    coeff=np.linalg.solve(gram[valid],(draw[valid]@rhs)[...,None])[:,:,0]
    unit=-C_LIGHT*1e-9*np.array([1/EPOCH,2/EPOCH**2])
    measured=np.linalg.lstsq(x,y,rcond=None)[0][1:]*unit
    b=coeff[:,1:]*unit
    return measured,np.cov(b.T),np.quantile(b,[.025,.975],axis=0),len(b)


def measure(r):
    rec=r["recording"];clock=int(r["clock"])
    folder=REPORTS/rec
    seal=json.loads((folder/"sha256.json").read_text())
    d=sealed(folder,seal,"full/velocity-diagnostics.json")
    # Only recording-level hardware and clock-epoch fields are read from this
    # report. Its orbit associations, site, per-clock velocity and TLE are unused.
    metadata=sealed(folder,seal,"full/los-metrics.json")
    assert d["recording"]==rec and d["source_capture_sha256"]==metadata["source_capture_sha256"]
    c=next(c for c in d["clocks"] if c["clock"]==clock)
    supported=[slot for slot in c["slots"] if "delay_ns" in slot]
    slots=np.array([i["slot"] for i in supported])
    t=np.array([i["time_s"] for i in supported])
    y=np.array([i["delay_ns"] for i in supported])
    assert np.allclose(y,(np.array([i["start_sample"] for i in supported])-slots*80000)*1e9/60000000,rtol=0,atol=1e-8)
    z,cov,ci,n=covariance(slots,t,y)
    field=c["fields"]["delay_ns"]["orders"]
    quad=field["quadratic"]
    np.testing.assert_allclose(z,-C_LIGHT*1e-9*np.array([quad["midpoint_slope"],quad["midpoint_curvature"]]),atol=1e-6,rtol=0)
    for j,k in enumerate(("slope_95","curvature_95")):
        np.testing.assert_allclose(ci[:,j],-C_LIGHT*1e-9*np.array(quad[k][::-1]),atol=1e-5,rtol=0)
    rf=metadata["sky_frequency_hz"]
    result=dict(recording=rec,clock=clock,midpoint_utc_ns=metadata["midpoint_utc_ns"],
        midpoint_s=EPOCH,rate_mps=z[0],accel_mps2=z[1],se_rate_mps=np.sqrt(cov[0,0]),
        se_accel_mps2=np.sqrt(cov[1,1]),cov_rate_accel=cov[0,1],
        rate_ci_low=ci[0,0],rate_ci_high=ci[1,0],accel_ci_low=ci[0,1],accel_ci_high=ci[1,1],
        span_start_s=t.min(),span_stop_s=t.max(),observed_anchors=len(t),
        clock_blocks=len(set(slots//25)),bootstrap_valid=n,rate_physical_sign_mps=-z[0],
        accel_physical_sign_mps2=-z[1],cubic_accel_mps2=-C_LIGHT*1e-9*field["cubic"]["midpoint_curvature"],
        quadratic_held_delay_error_ns=quad["held_mae"],cubic_held_delay_error_ns=field["cubic"]["held_mae"],
        sky_hz=rf,channel=d["channel"])
    for label,field in (("preamble","preamble_khz"),("cp","prefix_khz")):
        f=c["fields"][field];s=f["orders"].get("linear",{})
        factor=-1000*C_LIGHT/rf
        result[label+"_rate_mps"]=factor*s["coefficients"][0] if s.get("midpoint_slope") is not None else None
        result[label+"_accel_mps2"]=factor*s["midpoint_slope"] if s.get("midpoint_slope") is not None else None
        lower,upper=s.get("slope_95") or (None,None)
        result[label+"_accel_ci_low"]=factor*upper if upper is not None else None
        result[label+"_accel_ci_high"]=factor*lower if lower is not None else None
    return result


def distribution(a):
    a=np.array(a)
    return dict(n=len(a),median=float(np.median(a)),q025_q975=np.quantile(a,[.025,.975]).tolist(),
        med_abs=float(np.median(abs(a))),p90_abs=float(np.quantile(abs(a),.9)),
        p95_abs=float(np.quantile(abs(a),.95)),max_abs=float(max(abs(a))))


def historical(excluded):
    # Calibration uses other spacecraft only. The two sources use known receiver
    # coordinates for reference comparisons and are never read by measure().
    ids=rows(RESEARCH/"20261205-radial-velocity-accuracy/identified-clocks.csv")
    ids=[r for r in ids if int(r["norad"]) not in excluded]
    by_id=defaultdict(list)
    for r in ids:
        by_id[int(r["norad"])].append(float(r["stretch_mps"])+float(r["tle_mps"]))
    b=np.median([np.median(v) for v in by_id.values()])
    latest_id=max(r["recording"] for r in ids)
    res=[]
    meta=rows(RESEARCH/"20261205-radial-velocity-accuracy/previous/one-second-identities.csv")
    previous=RESEARCH/"20261205-radial-velocity-accuracy/previous/one-second-scans.csv"
    seals={r["burst"]:r["seal_sha256"] for r in rows(previous)}
    for r in meta:
        if r["orbit_status"]!="position_candidate" or int(r["norad"]) in excluded:
            continue
        rec=r["burst"]
        assert latest_id<rec<"20261205T030000Z"
        folder=REPORTS/rec; archive=sealed(folder,{"sha256.json":seals[rec]},"sha256.json")
        d=sealed(folder,archive,"full/velocity-diagnostics.json")
        c=next(c for c in d["clocks"] if c["clock"]==int(r["clock"]))
        f=c["fields"]["delay_ns"]["orders"].get("quadratic",{})
        if f.get("midpoint_slope") is None or f.get("midpoint_curvature") is None:continue
        o=c["orbit"]
        assert o["norad"]==int(r["norad"])
        z=-C_LIGHT*1e-9*f["midpoint_slope"]
        az=-C_LIGHT*1e-9*f["midpoint_curvature"]
        res.append(dict(recording=rec,clock=r["clock"],norad=r["norad"],raw_mps=z,accel_mps2=az,
            rate_error_mps=z+b-o["range_rate_mps"],accel_error_mps2=az-o["range_accel_mps2"]))
    save("earlier-validation.csv",res)
    per_sat=defaultdict(list)
    for r in res:per_sat[r["norad"]].append((r["rate_error_mps"],r["accel_error_mps2"]))
    e=np.array([np.median(v,axis=0) for v in per_sat.values()])
    report=dict(older_ID_clocks=len(ids),older_ID_satellites=len(by_id),calibration_b_mps=b,
        earlier_one_second_clocks=len(res),earlier_one_second_satellites=len(e),
        rate_errors_satellite_median=distribution(e[:,0]),accel_errors_satellite_median=distribution(e[:,1]),
        per_clock_rate=distribution([r["rate_error_mps"] for r in res]),
        per_clock_accel=distribution([r["accel_error_mps2"] for r in res]),
        rate_accel_error_spearman=float(__import__("scipy.stats",fromlist=["spearmanr"]).spearmanr(*e.T).statistic))
    # Match a Gaussian core scale to the historical absolute 90th percentile,
    # with explicit residual tail data available for non-Gaussian alternatives.
    for key,source in (("prior_rate_sd_mps","rate_errors_satellite_median"),("prior_accel_sd_mps2","accel_errors_satellite_median")):
        report[key]=report[source]["p90_abs"]/1.6448536269514722
    return report


def main():
    part=rows(RESEARCH/"20261206-filter-sweep/partition.csv")
    roster=[r for r in part if r["split"]=="confirmation" and "inside" in r["roles"].split(",")]
    assert len(roster)==6
    pure=[measure(r) for r in roster]
    cal=historical({int(r["norad"]) for r in roster})
    dump(cal,"calibration.json")
    for r in pure:
        r.update(calibration_b_mps=cal["calibration_b_mps"],
                 prior_rate_sd_mps=cal["prior_rate_sd_mps"],prior_accel_sd_mps2=cal["prior_accel_sd_mps2"])
    save("rates.csv",pure)
    print(cal)


if __name__=="__main__": main()
