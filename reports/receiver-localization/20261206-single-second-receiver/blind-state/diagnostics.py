"""Evaluate already-frozen site-blind states against conditional catalog comparisons."""
import argparse
import numpy as np
from refit import ROOT, RESEARCH, read, write, clocks


def states(rows,cols):
    return np.array([[float(r[k]) for k in cols] for r in rows])


def summary(split):
    out = ROOT if split=="confirmation" else ROOT/"development"
    comparisons=[]
    for row in clocks(split):
        key=row["recording"]
        rr=read(out/(key+"-candidates.csv"))
        grade=read(out/(key+"-held.csv"))
        tab=read(RESEARCH/"20261205-fullsamp07-causal/frames/parts"/(row["name"][:-4]+".csv"))
        near=min(tab,key=lambda r:abs(float(r["time_s"])-.5))
        dt=float(near["time_s"])-.5
        target_p=states([near],[f"truth_{i}_m" for i in "xyz"])[0]
        target_v=states([near],[f"truth_v{i}_mps" for i in "xyz"])[0]
        winner=np.array([r["winner"]=="1" for r in rr])
        pos=states(rr,[i+"_m" for i in "xyz"])
        vel=states(rr,["v"+i+"_mps" for i in "xyz"])
        acc=states(rr,["a"+i+"_mps2" for i in "xyz"])
        weight=np.array([float(r["weight"]) for r in rr])
        dp=pos+vel*dt+.5*acc*dt**2-target_p
        dv=vel+acc*dt-target_v
        # Typical disagreement between possible satellite states, independent of catalog.
        q=lambda values,quant: np.interp(quant, np.cumsum(weight[np.argsort(values)]),np.sort(values))
        distance=np.linalg.norm(pos-np.median(pos[winner],axis=0),axis=1)
        dvel=np.linalg.norm(vel-np.median(vel[winner],axis=0),axis=1)
        divs=[sum(int(r[f"total{i}"]) for r in grade) for i in range(4)]
        hit=[sum(int(r[f"hits{i}"]) for r in grade) for i in range(4)]
        pe=np.median(dp[winner],axis=0); ve=np.median(dv[winner],axis=0)
        comparisons.append(dict(recording=key,clock=row["clock"],split=split,frames=sum(int(r["frames"]) for r in grade),
                                candidates=len(rr),held_target_signs=divs[0],held_target_match=hit[0]/divs[0],
                                mean_control_match=np.mean(np.array(hit[1:])/divs[1:]),
                                rms_candidate_spread_m=np.sqrt(weight@distance**2),candidate_spread90_m=q(distance,.9),
                                candidate_spread90_mps=q(dvel,.9),weight_over_100km=weight[distance>1e5].sum(),
                                reference_position_difference_m=np.linalg.norm(pe),reference_velocity_difference_mps=np.linalg.norm(ve),
                                **dict(zip(("dx_m","dy_m","dz_m"),pe,strict=True)),
                                **dict(zip(("dvx_mps","dvy_mps","dvz_mps"),ve,strict=True))))
    write(out/"diagnostics.csv",comparisons)
    print(split,"median reference differences",*[np.median([r[k] for r in comparisons]) for k in
          ("reference_position_difference_m","reference_velocity_difference_mps")])


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("split",choices=("development","confirmation"),default="confirmation",nargs="?")
    summary(parser.parse_args().split)
