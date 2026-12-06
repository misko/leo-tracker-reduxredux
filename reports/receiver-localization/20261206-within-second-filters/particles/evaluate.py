"""Test causal sequential importance weighting inside individual rooftop captures."""
import csv
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from scipy.special import softmax

OUT = Path(__file__).resolve().parent
RESEARCH = OUT.parents[1]
ARCHIVE = RESEARCH / "20261205-fullsamp07-alternate"
CAUSAL = RESEARCH / "20261205-fullsamp07-causal/frames"
sys.path[:0] = [str(ARCHIVE / "source"), str(ARCHIVE / "source/src")]
from tools.rooftop_burst_replay import fullsamp06_joint, fullsamp07_alternate

BITS = np.arange(64, dtype=np.uint64)
NAMES = ("fullsamp07", "frozen_bank", "sequential")


def csv_rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def enroll():
    paired = {(r["recording"], r["clock"]): r for r in csv_rows(CAUSAL / "coverage.csv")
              if r["cohort"] == "prior" and int(r["paired"])}
    rows = [r for r in csv_rows(ARCHIVE/"roster.csv") if (r["recording"],r["clock"]) in paired]
    key = lambda r: hashlib.sha256(("forward-particle-clip-v1/" + r["name"]).encode()).digest()
    roster, seen = [], set()
    for r in sorted(rows, key=key):
        if r["cycle"] not in seen:
            roster.append(r | {"norad": paired[(r["recording"],r["clock"])]["norad"]})
            seen.add(r["cycle"])
        if len(roster) == 32:
            break
    return roster


def particles(fits, tmid):
    options = []
    for i in sorted(np.flatnonzero(fits["eligible"]), key=lambda j:-fits["raw_scores"][j]):
        state = fits["states"][i]
        if not any(np.array_equal(state, fits["states"][j]) for j in options):
            options.append(i)
    family = softmax(fits["raw_scores"][options] * 16)
    states, mass = [], []
    for prior, i in zip(family, options, strict=True):
        state = fits["states"][i]
        states.append(state); mass.append(prior*.5)
        for dp, dv in ((.125,.5), (2.,4.), (16.,32.)):
            for axis in range(3):
                for sign in (-1,1):
                    for perturb_velocity in (False, True):
                        v, p = state[1].copy(), state[0].copy()
                        if perturb_velocity:
                            v[axis] += sign*dv
                            p[axis] += sign*dv*(.5-tmid)
                        else:
                            p[axis] += sign*dp
                        states.append(np.stack([p,v,fullsamp06_joint.acceleration(p,v)]))
                        mass.append(prior*.5/36)
    return np.array(states), np.array(mass), len(options)


def state_at(states, t):
    dt=t-.5
    return states[:,0]+dt*states[:,1]+.5*dt*dt*states[:,2], states[:,1]+dt*states[:,2]


def bits_of(p):
    return ((np.ascontiguousarray(p).view("<u8")[..., None] >> BITS) & 1).astype(bool)


def score(row):
    name=row["name"]
    clk=ARCHIVE/"clocks"/name
    truth_rows=csv_rows(CAUSAL/"parts"/(Path(name).stem+".csv"))
    trace, errors, held_ids, per_frame = [], [], [], []
    hits=np.zeros((3,4,3,64),dtype="i8"); totals=np.zeros((4,3,64),dtype="i8")
    brier=np.zeros((2,4,3,64),dtype="f8")
    with np.load(clk) as z, np.load(row["native_path"]) as primary, np.load(row["rf_path"]) as secondary:
        assert digest(row["native_path"])==row["native_sha"]==str(z["native_sha"])
        assert digest(row["rf_path"])==row["rf_sha"]==str(z["rf_sha"])
        for src in (primary, secondary):
            for k in ("time_s","fold","slot","counter8"):
                np.testing.assert_array_equal(src[k],z[k])
        soft=np.stack([primary["soft"][:,0],secondary["sss_bounded"]],axis=1)
        time, fold, clean = z["time_s"], z["fold"], z["clean"]
        released=z["states"][z["arms"].tolist().index("protected")]
        truth={int(r["slot"]): r for r in truth_rows}
        slot=z["slot"]
        for k in range(4):
            train=clean & (fold!=k)
            warm=np.flatnonzero(train)[:48]
            meta=dict(fold=k,warm_rows=len(warm),forecast_frames=0,updates=0)
            trace.append(meta)
            if len(warm)!=48 or not np.isfinite(released[k]).all():
                meta["status"]="unavailable"
                continue
            meta.update(warm_end_s=float(time[warm[-1]]),warm_start_s=float(time[warm[0]]))
            if not np.any(clean[warm[-1]+1:] & (fold[warm[-1]+1:]==k)):
                meta["status"]="no_following_held"
                continue
            fits=fullsamp07_alternate.fit(row["recording"],time[warm]-.5,
                np.rint(time[warm]*480e6).astype("i8")//480000,soft[warm])
            if fits["winner"]<0:
                meta["status"]="no_warm_fit"
                continue
            states, prior, families=particles(fits, np.mean(time[warm]))
            logw=np.log(np.maximum(prior,1e-300))
            n_particles=len(logw)
            meta.update(families=families,n_particles=n_particles,status="fit")
            for i in np.flatnonzero(clean & (np.arange(len(time))>warm[-1])):
                p,v=state_at(states,time[i]); signs=bits_of(p)
                if train[i]:
                    observed=np.clip(soft[i,:,0,:,16:43].mean(axis=0),-1,1)
                    den=np.abs(observed).sum()
                    if den:
                        logw+=2*np.einsum("nab,ab->n",1.-2*signs[...,16:43],observed)/den
                        logw-=np.max(logw)
                    meta["updates"]+=1
                    continue
                if int(slot[i]) not in truth:
                    continue
                ref=truth[int(slot[i])]
                assert int(ref["fold"])==k and float(ref["time_s"])==time[i]
                base_p,base_v=state_at(released[k:k+1],time[i])
                weights=softmax(logw)
                frozen=np.einsum("n,nab->ab",prior,signs)
                active=np.einsum("n,nab->ab",weights,signs)
                base_bits=bits_of(base_p)[0]
                map_states=[np.argmax(prior),np.argmax(logw)]
                probs=np.stack([frozen,active])
                selected=[np.where(np.abs(pp-.5)>1e-12,pp>.5,signs[mp]) for pp,mp in zip(probs,map_states,strict=True)]
                forecasts=np.stack([base_bits,*selected])
                yes=(np.signbit(soft[i,0])==np.signbit(soft[i,1])) & (abs(soft[i,0])>=.55) & (abs(soft[i,1])>=.55)
                obs=np.signbit(soft[i,0])
                correct = yes[None] & (forecasts[:,None]==obs[None])
                hits+=correct; totals+=yes
                per_frame.append([i, int(time[i]*4), meta["updates"], yes[0].sum(),
                                  *correct[:,0].sum(axis=(1,2)).tolist()])
                brier+=yes[None]*(probs[:,None]-obs[None])**2
                tp=np.array([float(ref[f"truth_{a}_m"]) for a in "xyz"])
                tv=np.array([float(ref[f"truth_v{a}_mps"]) for a in "xyz"])
                pos_err=np.linalg.norm(np.vstack([base_p,p[map_states]])-tp,axis=1)
                vel_err=np.linalg.norm(np.vstack([base_v,v[map_states]])-tv,axis=1)
                np.testing.assert_allclose([pos_err[0],vel_err[0]],[float(ref["pos7_m"]),float(ref["vel7_mps"])],rtol=0,atol=2e-8)
                errors.append([pos_err,vel_err]); held_ids.append(int(slot[i]))
                meta["forecast_frames"]+=1
            meta["final_ess"]=float(1/np.sum(softmax(logw)**2))
    dest=OUT/"outputs"/name
    np.savez_compressed(dest,hits=hits,totals=totals,brier=brier,held_slots=held_ids,
                        errors=np.array(errors),per_frame=np.asarray(per_frame).reshape(-1,7))
    with dest.with_suffix(".json").open("w") as f: json.dump(trace,f)
    return name,len(held_ids)


def summarize(roster):
    all_hits=[];all_totals=[];all_brier=[];scan_errors=[];traces=[];per_frame=[]
    for row in roster:
        path=OUT/"outputs"/row["name"]
        with np.load(path) as z:
            all_hits.append(z["hits"]);all_totals.append(z["totals"]);all_brier.append(z["brier"])
            if len(z["errors"]):
                scan_errors.append(np.median(z["errors"],axis=0))
            if "per_frame" in z:
                per_frame.append(z["per_frame"])
        traces.extend(json.loads(path.with_suffix(".json").read_text()))
    hits=np.sum(all_hits,axis=0);tot=np.sum(all_totals,axis=0);bs=np.sum(all_brier,axis=0)
    result=dict(clips=len(roster),contributing_clips=len(scan_errors),folds=len(traces),
        folds_with_fits=sum(t["status"]=="fit" for t in traces),frames=sum(t["forecast_frames"] for t in traces),
        native_paired_frames=sum(int(r["paired"]) for r in csv_rows(CAUSAL/"coverage.csv") if any(
            r["recording"]==a["recording"] and r["clock"]==a["clock"] for a in roster)),
        models=NAMES,median_scan_3d_position_m=np.median(scan_errors,axis=0)[0].tolist(),
        median_scan_3d_velocity_mps=np.median(scan_errors,axis=0)[1].tolist(),scores={})
    for title,band in (("all",slice(None)),("0_15",slice(0,16)),("16_42",slice(16,43))):
        den=tot[...,band].sum(axis=(1,2))
        result["scores"][title]={"signs_placements":den.tolist(),
            "all_placements_percent":(100*hits[...,band].sum(axis=(2,3))/den).tolist(),
            "xyz_target_percent":(100*hits[:,0,:,band].sum(axis=-1)/tot[0,:,band].sum(axis=-1)).tolist(),
            "brier_frozen_sequential":(bs[...,band].sum(axis=(2,3))/den).tolist()}
    counts=np.array(all_hits)[..., :].sum(axis=(3,4))
    q=np.array(all_totals).sum(axis=(2,3))
    rng=np.random.default_rng(72051)
    draw=rng.integers(0,len(roster),(3000,len(roster)))
    increments=(counts[draw,2].sum(1)-counts[draw,1].sum(1))/q[draw].sum(1)
    result["cluster_95_target_update_minus_frozen_pp"]=np.percentile(100*increments[:,0],[2.5,97.5]).tolist()
    result["cluster_95_target_minus_controls_update_minus_frozen_pp"]=np.percentile(100*(increments[:,0]-increments[:,1:].mean(1)),[2.5,97.5]).tolist()
    if len(per_frame)==len(roster):
        frames=np.concatenate(per_frame)
        assert np.array_equal(frames[:,4:].sum(0),hits[:,0].sum((1,2)))
        def group(mask):
            a=frames[mask]
            return dict(frames=len(a),qualified=int(a[:,3].sum()),
                        percent=(100*a[:,4:].sum(0)/a[:,3].sum()).tolist() if len(a) else [])
        result["quarter"]=[group(frames[:,1]==q) for q in range(4)]
        result["training_updates"]={f"{lo}–{hi}":group((frames[:,2]>=lo)&(frames[:,2]<=hi))
                                   for lo,hi in ((0,15),(16,63),(64,255),(256,1000))}
    (OUT/"summary.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps(result),flush=True)


if __name__=="__main__":
    roster=enroll()
    (OUT/"outputs").mkdir(exist_ok=True)
    if len(sys.argv) == 1:
        (OUT/"roster.json").write_text(json.dumps(roster,indent=2)+"\n")
        summarize(roster)
    else:
        for r in roster[int(sys.argv[1])::int(sys.argv[2])]:
            path = OUT/"outputs"/r["name"]
            complete = path.with_suffix(".json").exists()
            if complete and len(sys.argv)>3:
                with np.load(path) as archived:
                    complete = "per_frame" in archived
            if not complete:
                print(*score(r),flush=True)
