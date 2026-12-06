"""Compare short-gap dynamical predictions conditional on independently matched tracks."""
import json
from collections import defaultdict

import numpy as np

from run import ARCHIVE, OUT, bits, pack, propagate


def main():
    coverage=bits.readcsv(ARCHIVE/"frames/coverage.csv")
    state={(r["recording"],int(r["clock"])):(pack(r),r) for r in coverage if int(r["paired"])}
    target=defaultdict(list)
    for link in bits.readcsv(OUT/"links.csv"):
        target[link["recording"],int(link["clock"])].append(link)
    result=[]
    for (rec,c),links in target.items():
        ref,row=state[rec,c]
        values=defaultdict(list)
        for link in links:
            f=int(link["fold"])
            base,prev=state[link["prior_rec"],int(link["prior_clock"])]
            dt=(int(row["midpoint_utc_ns"])-int(prev["midpoint_utc_ns"]))*1e-9
            assert abs(dt-float(link["interval_s"]))<1e-9
            p,v,a=base[f]
            est,_=propagate(base[f,:2].ravel(),np.eye(6),dt)
            current=ref[f,:2].ravel()
            forecasts={"constant_velocity":np.r_[p+dt*v,v],
                       "fitted_acceleration":np.r_[p+dt*v+.5*dt*dt*a,v+dt*a],
                       "gravity_j2":est}
            for method,forecast in forecasts.items():
                values[method].append(np.linalg.norm((forecast-current).reshape(2,3),axis=1))
        for name,val in values.items():
            diff=np.median(val,axis=0)
            result.append(dict(recording=rec,clock=c,method=name,position_m=diff[0],speed_mps=diff[1]))
    bits.writecsv(OUT/"coast.csv",result)
    summary={name:np.median([[r["position_m"],r["speed_mps"]] for r in result if r["method"]==name],axis=0).tolist()
             for name in {r["method"] for r in result}}
    print(summary)
    (OUT/"coast.json").write_text(json.dumps(summary,indent=2)+"\n")


if __name__ == "__main__":
    main()
