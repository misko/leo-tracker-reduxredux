"""Ablate satellite hypotheses while keeping each recording's clock data fixed."""
import argparse
from pathlib import Path
import sys

import numpy as np

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[1]
sys.path.insert(0,str(ROOT))
from map_receiver import Grid, RATE_BIAS_SD, candidate_list, hpd, read, write

METHODS=("single","four_winners","candidates","equal_candidates","transferred","transferred_high_drift")


def states_and_weights(raw):
    states=candidate_list(raw)
    p=np.array([s[1] for s in states])
    winners=np.array([int(r["winner"]) for r in raw],bool)
    assert winners.sum()==4
    # An actual fold winner minimizing distance to the other three winners.
    center=np.flatnonzero(winners)[np.linalg.norm(p[winners,None]-p[None,winners],axis=2).sum(1).argmin()]
    weights=np.zeros((len(raw),4))
    weights[center,0]=1
    weights[winners,1]=.25
    weights[:,2]=[s[0] for s in states]
    folds=[r["fold"] for r in raw]
    weights[:,3]=[.25/folds.count(f) for f in folds]
    np.testing.assert_allclose(weights.sum(0),1.)
    return states,weights,center


def base_likelihood(cells,grid,z,state,high_drift=False):
    _,p,v,a=state
    q=p-grid.r[cells]
    d=np.linalg.norm(q,axis=1)
    u=q/d[:,None]
    g=u@v
    h=u@a+((v-g[:,None]*u)**2).sum(1)/d
    dg=z[0]-g
    dh=z[1]-h
    vg=z[2]**2+RATE_BIAS_SD**2
    vh=z[3]**2+(50 if high_drift else 15)**2
    det=vg*vh-z[4]**2
    assert det>0
    return np.exp(-.5*(vh*dg*dg-2*z[4]*dg*dh+vg*dh*dh)/det)/np.sqrt(det)


def run_one(grid,raw,trans,row,out,save_maps):
    states,weights,center=states_and_weights(raw)
    z=[float(row[k]) for k in ("rate_mps","accel_mps2","se_rate_mps","se_accel_mps2","cov_rate_accel")]
    maps=np.zeros((len(METHODS),len(grid.area)))
    for state,w in zip(states,weights,strict=True):
        visible=np.flatnonzero(grid.up@state[1]>grid.tangent)
        density=base_likelihood(visible,grid,z,state)
        for k in np.flatnonzero(w):
            maps[k,visible]+=w[k]*density
    for state in candidate_list(trans):
        visible=np.flatnonzero(grid.up@state[1]>grid.tangent)
        for k,high in ((4,False),(5,True)):
            maps[k,visible]+=state[0]*base_likelihood(visible,grid,z,state,high)
    rec=row["recording"]
    result=[]
    for k,method in enumerate(METHODS):
        maps[k],stats=hpd(grid,maps[k])
        result.append(dict(recording=rec,clock=row["clock"],method=method,**stats))
    r0=maps[0]
    for k,r in enumerate(result):
        r["tv_vs_single"]=.5*np.dot(grid.area,abs(maps[k]-r0))
        r["tv_vs_candidates"]=.5*np.dot(grid.area,abs(maps[k]-maps[2]))
        r["medoid_fold"]=raw[center]["fold"]
        r["medoid_family"]=raw[center]["family"]
    if save_maps:
        np.savez_compressed(out/(rec+".npz"),lat=grid.lat,lon=grid.lon,
                            **{m:maps[k].reshape(grid.shape).astype("f4") for k,m in enumerate(METHODS)})
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--step",type=float,default=.25)
    parser.add_argument("--save-maps",action="store_true")
    args=parser.parse_args()
    grid=Grid(args.step)
    out=OUT/f"grid-{args.step:g}"
    out.mkdir(exist_ok=True)
    native=read(ROOT/"blind-state/candidates.csv")
    transfer=read(OUT/"state/blind-candidate-plus-transfer.csv")
    data=[]
    for row in read(ROOT/"rates/rates.csv"):
        rec=row["recording"]
        subset=lambda table:[r for r in table if r["recording"]==rec and r["clock"]==row["clock"]]
        data.extend(run_one(grid,subset(native),subset(transfer),row,out,args.save_maps))
        print(rec,flush=True)
    write(out/"regions.csv",data)


if __name__=="__main__": main()
