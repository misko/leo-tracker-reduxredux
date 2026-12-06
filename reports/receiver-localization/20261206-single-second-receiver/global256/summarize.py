"""Tabulate distributions, retained coverage and paired effects across geometries."""
from pathlib import Path
import csv
import json
import numpy as np


OUT=Path(__file__).resolve().parent
def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def main():
    data=read(OUT/"maps-0.25.csv")
    fine=read(OUT/"maps-0.125.csv")
    coarse={(r["case"],r["method"]):float(r["area90_km2"]) for r in data}
    diff=np.array([abs(coarse[r["case"],r["method"]]/float(r["area90_km2"])-1) for r in fine])
    methods=list(dict.fromkeys(r["method"] for r in data))
    by_method={}
    for m in methods:
        rows=[r for r in data if r["method"]==m]
        def stat(rows):
            a=np.array([float(r["area90_km2"]) for r in rows])
            coverage=[int(r["covers90"]) for r in rows if r["covers90"]!=""]
            return dict(n=len(rows),p10_p50_p90_area90=np.quantile(a,[.1,.5,.9]).tolist(),
                        count_cover90=sum(coverage) if coverage else None,
                        count_cover50=sum(int(r["covers50"]) for r in rows) if coverage else None)
        by_method[m]=stat(rows)
        if m in ("rate","slope","both"):
            by_method[m]["elevation"]=dict()
            for low,high in ((0,10),(10,30),(30,90)):
                sub=[r for r in rows if low<=float(r["elevation_deg"])<high]
                by_method[m]["elevation"][f"{low}-{high}"]=stat(sub)
    q=np.array([coarse[str(i),"rate"]/coarse[str(i),"both"] for i in range(256)])
    older=[float(r["area90_km2"])/coarse[r["case"],"both"] for r in data if r["method"]=="prior-tle"]
    prior_pairs={r["case"] for r in data if r["method"]=="prior-tle"}
    info=dict(methods=by_method,rate_to_both_area_ratio_p10_p50_p90=np.quantile(q,[.1,.5,.9]).tolist(),
              cases_smaller_both=int((q>1).sum()),prior_tle_to_current_paired_median=float(np.median(older)),
              matched_current_cover90=sum(int(r["covers90"]) for r in data if r["method"]=="both" and r["case"] in prior_pairs),
              fine_grid_p50_max_relative_change=np.quantile(diff,[.5,1]).tolist())
    (OUT/"localization-summary.json").write_text(json.dumps(info,indent=2)+"\n")
    for m,v in by_method.items():
        print(m, v)
    print({k:v for k,v in info.items() if k!="methods"})


if __name__=="__main__":main()
