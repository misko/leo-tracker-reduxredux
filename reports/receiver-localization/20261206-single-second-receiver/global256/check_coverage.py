"""Exploratory region recalibration with disjoint residual-donor spacecraft."""
import csv
import hashlib
import json
import math
from pathlib import Path
import numpy as np
from concurrent.futures import ThreadPoolExecutor
import invert

OUT=Path(__file__).resolve().parent
levels=np.array([.9,.91,.92,.93,.94,.95,.96,.97,.98,.985,.99,.995,.998,.999,.9995,.9999,1.])


def order(text):
    return hashlib.sha256(("global256-region-check-v1/"+text).encode()).hexdigest()


def run():
    with (OUT/"maps-0.25.csv").open() as f:
        rows=[r for r in csv.DictReader(f) if r["method"]=="both"]
    groups=sorted(set(r["error_donor"] for r in rows),key=order)
    assert len(groups)==66
    def example(g):
        return min((r for r in rows if r["error_donor"]==g),key=lambda r:order("case/"+r["case"]))
    scale=[example(g) for g in groups[:33]]
    k=math.ceil((1+len(scale))*.9)
    raw=np.sort([min(1.,float(r["mass_above_true_site"])) for r in scale])[k-1]
    used=float(raw)
    invert.prepare(.25)
    target=[r for r in rows if r["error_donor"] in groups[33:]]
    def area_at_rerun(row):
        i=int(row["case"])
        p,v,a=(invert.orbits[f"measured_{field}"][i] for field in "pva")
        measured=np.array([invert.orbits["true_range_rate_mps"][i],invert.orbits["true_range_accel_mps2"][i]])+invert.errors[i]
        indices=np.flatnonzero(invert.grid.up@p>invert.grid.tangent)
        density=invert.estimates(invert.grid.r[indices],measured,p,v,a,prior_only=True)["prior-tle"]
        rank=np.argsort(-density)
        areas=invert.grid.area[indices][rank]
        cdf=np.cumsum(density[rank]*areas); cdf/=cdf[-1]
        return row["case"],float(np.interp(used,np.r_[0.,cdf],np.r_[0.,np.cumsum(areas)]))
    with ThreadPoolExecutor(3) as pool:
        size=dict(pool.map(area_at_rerun,target))
    def grade(test):
        area=np.array([size[r["case"]] for r in test])
        h=sum(float(r["mass_above_true_site"])<=used and int(r["horizon_covers"]) for r in test)
        return dict(cases=len(test),original_covers=sum(int(r["covers90"]) for r in test),new_covers=h,
                    old_area_median_km2=float(np.median([float(r["area90_km2"]) for r in test])),
                    new_area_median_km2=float(np.median(area)))
    results=dict(calibration_donors=33,raw_threshold=float(raw),applied_threshold=used,order_stat=k,
                one_per_reserved_donor=grade([example(g) for g in groups[33:]]),
                all_reserved_geometries=grade([r for r in rows if r["error_donor"] in groups[33:]]))
    (OUT/"region-check.json").write_text(json.dumps(results,indent=2)+"\n")
    print(json.dumps(results,indent=2))


if __name__=="__main__": run()
