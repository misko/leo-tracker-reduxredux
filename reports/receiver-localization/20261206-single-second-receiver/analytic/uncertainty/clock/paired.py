"""Compare fold-coupled and independent RF-derived state/timing perturbations."""
import csv
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

OUT=Path(__file__).resolve().parent
STUDY=OUT.parents[2]
sys.path.insert(0,str(STUDY/"rates"))
import replay
sys.path.insert(0,str(STUDY))
import map_receiver as maps

FIELDS=("x_m","y_m","z_m","vx_mps","vy_mps","vz_mps")
COV_FIELDS=("se_rate_mps","se_accel_mps2","cov_rate_accel")
RATES=("rate_mps","accel_mps2")


def selected_clock(row, clock_info):
    rec=row["recording"]
    folder=replay.REPORTS/rec
    seal=json.loads((folder/"sha256.json").read_text())
    data=replay.sealed(folder,seal,"full/velocity-diagnostics.json")
    timing=next(c for c in data["clocks"] if c["clock"]==int(row["clock"]))
    supported=[s for s in timing["slots"] if "delay_ns" in s]
    assert (data["recording"],timing["clock"])==(rec,int(row["clock"]))
    for path,sha in (("native_path","native_sha"),("rf_path","rf_sha")):
        assert hashlib.sha256(Path(row[path]).read_bytes()).hexdigest()==row[sha]
    with np.load(row["native_path"]) as a, np.load(row["rf_path"]) as b:
        for key in ("slot","fold","counter8","time_s"):
            np.testing.assert_array_equal(a[key],b[key])
        clean=np.isfinite(a["soft"][:,0]).all(axis=(1,2,3)) & np.isfinite(b["sss_bounded"]).all(axis=(1,2,3))
        lut={int(s):(int(f),t) for s,f,t,keep in zip(a["slot"],a["fold"],a["time_s"],clean,strict=True) if keep}
    slots=np.array([int(s["slot"]) for s in supported])
    native_fold=np.array([lut[s][0] if s in lut else -1 for s in slots])
    times=np.array([s["time_s"] for s in supported])
    delta=np.array([abs(t-lut[s][1]) for t,s in zip(times,slots) if s in lut])
    assert np.max(delta)<=.501/60e6
    delay=np.array([s["delay_ns"] for s in supported])
    np.testing.assert_allclose(delay,([s["start_sample"] for s in supported]-slots*80_000)/60e6*1e9,rtol=0,atol=1e-8)
    full,global_cov,_,_=replay.covariance(slots,times,delay)
    np.testing.assert_allclose(full,[float(clock_info[k]) for k in RATES],rtol=0,atol=1e-7)
    np.testing.assert_allclose([np.sqrt(global_cov[0,0]),np.sqrt(global_cov[1,1]),global_cov[0,1]],
                               [float(clock_info[k]) for k in COV_FIELDS],rtol=0,atol=1e-7)
    matched=native_fold>=0
    mrate,_,_,_=replay.covariance(slots[matched],times[matched],delay[matched])
    result=[]
    for f in range(4):
        train=matched & (native_fold!=f)
        z,C,ci,reps=replay.covariance(slots[train],times[train],delay[train])
        result.append(dict(recording=rec,clock=row["clock"],fold=f,anchors=len(slots),matched_anchors=int(matched.sum()),
                           training_anchors=int(train.sum()),held_anchors=int((native_fold==f).sum()),
                           timing_label_different=int(np.count_nonzero(matched & (native_fold!=[s["fold"] for s in supported]))),
                           valid_bootstrap=reps,**dict(zip(RATES,z,strict=True)),se_rate_mps=np.sqrt(C[0,0]),
                           se_accel_mps2=np.sqrt(C[1,1]),cov_rate_accel=C[0,1],rate_ci_low=ci[0,0],rate_ci_high=ci[1,0],
                           accel_ci_low=ci[0,1],accel_ci_high=ci[1,1],all_rate_mps=full[0],all_accel_mps2=full[1],
                           matched_rate_mps=mrate[0],matched_accel_mps2=mrate[1],time_match_max_ns=float(1e9*max(delta))))
    z=np.array([[r[k] for k in RATES] for r in result])
    dev=z-z.mean(axis=0)
    folded=dev.T@dev/4
    # Moment matching preserves the marginal block-bootstrap covariance when timing is a four-component mixture.
    within=global_cov-folded
    assert np.linalg.eigvalsh(within)[0]>0, "Fold perturbation exceeds timing sampling covariance"
    for f,r in enumerate(result):
        r.update(paired_rate_mps=full[0]+dev[f,0],paired_accel_mps2=full[1]+dev[f,1],
                 conditional_se_rate_mps=np.sqrt(within[0,0]),conditional_se_accel_mps2=np.sqrt(within[1,1]),
                 conditional_cov_rate_accel=within[0,1])
    return result


def fit():
    prior=replay.rows(STUDY/"rates/rates.csv")
    roster=replay.rows(STUDY.parent/"20261206-within-second-filters/kalman/roster.csv")
    lookup={(r["recording"],r["clock"]):r for r in roster}
    folds=[f for row in prior for f in selected_clock(lookup[row["recording"],row["clock"]],row)]
    maps.write(OUT/"fold-timing.csv",folds)
    candidates=replay.rows(STUDY/"blind-state/candidates.csv")
    blocks=[]
    for row in prior:
        rec=row["recording"]
        state=[];rate=[]
        for f in range(4):
            source=[s for s in candidates if s["recording"]==rec and int(s["fold"])==f]
            mass=np.array([float(s["weight"]) for s in source])
            np.testing.assert_allclose(mass.sum(),.25)
            state.append(np.average([[float(s[k]) for k in FIELDS] for s in source],axis=0,weights=mass))
            t=next(t for t in folds if t["recording"]==rec and t["fold"]==f)
            rate.append([t["paired_rate_mps"],t["paired_accel_mps2"]])
        a=np.array(state);b=np.array(rate)
        cross=((a-a.mean(0)).T@(b-b.mean(0)))/4
        for j,sk in enumerate(FIELDS):
            for k,zk in enumerate(RATES):
                blocks.append(dict(recording=rec,clock=row["clock"],state_coordinate=sk,timing_observable=zk,
                                   between_fold_cross_moment=float(cross[j,k])))
    maps.write(OUT/"between-fold-cross-moments.csv",blocks)
    return folds,candidates


def geographic(folds,candidates):
    grid=maps.Grid(.25); s=next(s for s in maps.SCENARIOS if s.name=="both")
    rows=[]
    for rec in sorted({r["recording"] for r in folds}):
        rs=sorted([r for r in folds if r["recording"]==rec],key=lambda r:r["fold"])
        v=[dict(rate_mps=r["paired_rate_mps"],accel_mps2=r["paired_accel_mps2"],
                se_rate_mps=r["conditional_se_rate_mps"],se_accel_mps2=r["conditional_se_accel_mps2"],
                cov_rate_accel=r["conditional_cov_rate_accel"]) for r in rs]
        ds=np.zeros((2,len(grid.area)))
        for q in (q for q in candidates if q["recording"]==rec):
            xyz=lambda prefix,unit:np.array([float(q[f"{prefix}{k}_{unit}"]) for k in "xyz"])
            p,vel,a=xyz("","m"),xyz("v","mps"),xyz("a","mps2")
            w=float(q["weight"]); f=int(q["fold"])
            ids=np.flatnonzero(grid.up@p>grid.tangent)
            g,h,gp,gv,hp,hv=maps.geometry(grid.r[ids],p,vel,a)
            var=maps.geometry_errors(gp,gv,hp,hv,s.sd_position,s.sd_velocity)
            kernels=np.stack([maps.likelihood(s,g,h,var,z) for z in v])
            ds[0,ids]+=w*kernels[f]
            ds[1,ids]+=w*kernels.mean(0)
        d0,stats0=maps.hpd(grid,ds[0]); d1,stats1=maps.hpd(grid,ds[1])
        row=dict(recording=rec,clock=rs[0]["clock"],total_variation=.5*np.dot(abs(d0-d1),grid.area))
        for pctl in (50,90):
            area=f"area{pctl}_km2";cut=f"cut{pctl}"
            row[f"paired_{area}"]=stats0[area];row[f"independent_{area}"]=stats1[area]
            row[f"paired_over_independent_{pctl}"]=stats0[area]/stats1[area]
            inside=(d0>=stats0[cut])&(d1>=stats1[cut])
            either=(d0>=stats0[cut])|(d1>=stats1[cut])
            row[f"region_jaccard_{pctl}"]=grid.area[inside].sum()/grid.area[either].sum()
        rows.append(row)
        print(rec,"TV",row["total_variation"],"area ratio",row["paired_over_independent_90"],flush=True)
    maps.write(OUT/"pairing-areas.csv",rows)


if __name__=="__main__":
    geographic(*fit())
