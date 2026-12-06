"""Forward-only rotating-Earth EKF on the frozen FULLSAMP07 frame comparison."""
import csv
import json
import sys
from collections import defaultdict
from itertools import groupby
from pathlib import Path

import numpy as np
from scipy.linalg import expm

OUT = Path(__file__).resolve().parent
ARCHIVE = OUT.parents[1] / "20261205-fullsamp07-causal"
sys.path.insert(0, str(ARCHIVE / "bits"))
import analyze as bits

OMEGA = 7.292115e-5
MU = 3.986004418e14
EARTH_R = 6378137.0
J2 = 1.08262668e-3
ROT = np.array([[0, -OMEGA, 0], [OMEGA, 0, 0], [0, 0, 0]])
I = np.eye(6)
AXES = tuple("xyz")
NAMES = ("fs07", "ekf", "velocity_only")


def accel(p, v):
    r = np.linalg.norm(p)
    zr = (p[2] / r) ** 2
    j2 = 1.5 * J2 * (EARTH_R / r)**2 * np.array([5*zr-1, 5*zr-1, 5*zr-3])
    return MU/r**3*p*(j2-1) - 2*ROT@v - ROT@(ROT@p)


def flow(state):
    return np.r_[state[3:], accel(state[:3], state[3:])]


def propagate(x, cov, dt):
    # Atmospheric drag, third bodies and higher harmonics are covered by process noise.
    n = int(np.ceil(dt / 5))
    h = dt / n
    x = x.copy()
    middle = x[:3] + .5*dt*x[3:]
    grad = np.stack([accel(middle+e, x[3:])-accel(middle-e, x[3:])
                     for e in np.eye(3)], axis=1)/2
    jac = np.block([[np.zeros((3,3)), np.eye(3)], [grad, -2*ROT]])
    phi = expm(jac*dt)
    for _ in range(n):
        k1 = flow(x)
        k2 = flow(x + h/2*k1)
        k3 = flow(x + h/2*k2)
        k4 = flow(x + h*k3)
        x += h/6*(k1 + 2*k2 + 2*k3 + k4)
    g = np.vstack([.5*dt**2*np.eye(3), dt*np.eye(3)])
    return x, phi@cov@phi.T + .05**2 * g@g.T


def pack(row):
    rec, clock = row["recording"], int(row["clock"])
    if row["cohort"] == "prior":
        with np.load(row["clock_input"]) as z:
            return z["states"][z["arms"].tolist().index("protected")]
    name = ARCHIVE/"frames/cache"/f"{rec}-c{clock:02d}.json"
    states = np.full((4, 3, 3), np.nan)
    for f in json.loads(name.read_bytes())["per_fold"]:
        if "position_m" in f:
            states[f["held_fold"]] = [f[k] for k in ("position_m","velocity_mps","acceleration_mps2")]
    return states


def noise(z, timing_s):
    drift = np.r_[z[3:], accel(z[:3], z[3:])]
    return np.diag([30.**2]*3 + [3.**2]*3) + timing_s**2 * np.outer(drift,drift)


def filter_scans(rows):
    """Independent track banks per fold. Ignore identity labels and all held rows."""
    bank = [[] for _ in range(4)]
    filtered = {}
    traces = []
    for rec, buckets in groupby(rows, lambda a: a["recording"]):
        group = list(buckets)
        for r in group:
            key = (rec, int(r["clock"]))
            raw = r["state"]
            filtered[key] = raw.copy()
        for f in range(4):
            live = bank[f]
            now = int(group[0]["midpoint_utc_ns"])
            assert all(r["midpoint_utc_ns"] == group[0]["midpoint_utc_ns"] for r in group)
            live[:] = [b for b in live if now-b["epoch"] <= 90e9]
            predicted = [propagate(b["state"],b["cov"],(now-b["epoch"])*1e-9)
                         if now-b["epoch"] >= 1e9 else None for b in live]
            candidates = {}
            for r in group:
                z = r["state"][f,:2].ravel()
                if np.isfinite(z).all():
                    candidates[int(r["clock"])] = [i for i,pr in enumerate(predicted)
                        if pr is not None and np.linalg.norm(pr[0][:3]-z[:3]) < 10_000
                        and np.linalg.norm(pr[0][3:]-z[3:]) < 200]
            used, new = set(), []
            for r in group:
                c = int(r["clock"])
                key = (rec,c)
                if c not in candidates:
                    continue
                z = r["state"][f,:2].ravel()
                time_std = (int(r["hi_utc_ns"])-int(r["lo_utc_ns"])) * .5e-9 / np.sqrt(3)
                meas = noise(z,time_std)
                x, cov = z, meas
                opts = candidates[c]
                if len(opts)==1 and sum(opts[0] in opt for opt in candidates.values()) == 1:
                    i, = opts
                    xpred, predcov = predicted[i]
                    k = np.linalg.solve(predcov+meas, predcov.T).T
                    x = xpred + k@(z-xpred)
                    cov = (I-k)@predcov@(I-k).T + k@meas@k.T
                    filtered[key][f,:2] = x.reshape(2,3)
                    old = live[i]
                    traces.append(dict(recording=rec,clock=c,fold=f,prior_rec=old["key"][0],
                                       prior_clock=old["key"][1],interval_s=(now-old["epoch"])*1e-9,
                                       dp_m=np.linalg.norm(xpred[:3]-z[:3]),
                                       dv_mps=np.linalg.norm(xpred[3:]-z[3:])))
                    used.add(i)
                new.append(dict(key=key,state=x,cov=cov,epoch=now))
            live[:] = [b for i,b in enumerate(live) if i not in used] + new
    return filtered,traces


def grade(rows, filtered, links):
    roster = {(r["recording"], r["clock"]):r for r in bits.readcsv(bits.ARCHIVE/"roster.csv")}
    scores=[]
    for r in rows:
        rec, c = r["recording"], int(r["clock"])
        key=(rec,c)
        if key not in links:
            continue
        frames=bits.readcsv(ARCHIVE/"frames/parts"/f"{rec}-c{c:02d}.csv")
        a,b = bits.readers(roster, rec, c, frames, [])
        good = (np.signbit(a)==np.signbit(b)) & (np.abs(a)>=.55) & (np.abs(b)>=.55)
        folds=np.array([int(t["fold"]) for t in frames])
        dt=np.array([float(t["time_s"])-.5 for t in frames])[:,None]
        truthp=np.array([[float(t[f"truth_{k}_m"]) for k in AXES] for t in frames])
        truthv=np.array([[float(t[f"truth_v{k}_mps"]) for k in AXES] for t in frames])
        base=r["state"]
        post=filtered[key]
        vel_only=base.copy()
        vel_only[:,1]=post[:,1]
        for name,states in zip(NAMES,(base,post,vel_only),strict=True):
            p,v,acc = np.moveaxis(states[folds],1,0)
            xyz=p+dt*v+.5*dt*dt*acc
            vel=v+dt*acc
            if name=="fs07":
                np.testing.assert_array_equal(xyz,bits.targets(frames,7))
            pos_err=np.linalg.norm(xyz-truthp,axis=1)
            vel_err=np.linalg.norm(vel-truthv,axis=1)
            if name=="fs07":
                np.testing.assert_allclose(vel_err,[float(t["vel7_mps"]) for t in frames],atol=1e-8)
            forecast=((np.ascontiguousarray(xyz,"<f8").view("<u8")[...,None] >> bits.SHIFTS)&1).astype(bool)
            hits=good & (forecast[:,None] == np.signbit(a))
            s=dict(recording=rec,clock=c,spacecraft=r["norad"],variant=name,
                   frames=len(frames),updated_folds=len(links[key]),pos=float(np.median(pos_err)),
                   vel=float(np.median(vel_err)))
            for band,sl in (("all",slice(None)),("mid",slice(16,43)),("low",slice(0,16))):
                for pl in range(4):
                    s[f"{band}_{pl}_hits"]=int(hits[:,pl,: ,sl].sum())
                    s[f"{band}_{pl}_qual"]=int(good[:,pl,: ,sl].sum())
            scores.append(s)
    return scores


def summarize(scores, traces, rows):
    results={}
    for n in NAMES:
        r=[s for s in scores if s["variant"]==n]
        # A scan can have two clocks. Reduce errors by clock then equal-weight scans.
        byrec=defaultdict(list)
        for s in r:
            byrec[s["recording"]].append([s["pos"],s["vel"]])
        per=np.array([np.median(vals,axis=0) for vals in byrec.values()])
        res=dict(median=np.median(per,axis=0).tolist(),p90=np.percentile(per,90,axis=0).tolist())
        if n=="fs07":
            baseline=per
        res["improved"]=np.sum(per<baseline,axis=0).tolist()
        res["median_paired_change"]=np.median(per-baseline,axis=0).tolist()
        for band in ("all","mid","low"):
            counts=np.array([[sum(s[f"{band}_{pl}_{kind}"] for s in r) for kind in ("hits","qual")]
                             for pl in range(4)])
            res[band+"_agreement"]=(counts[:,0]/counts[:,1]).tolist()
            res[band+"_counts"]=counts.tolist()
        results[n]=res
    truth={(r["recording"],int(r["clock"])): r["norad"] for r in rows}
    tagged=[t for t in traces if truth[(t["recording"],t["clock"])]==truth[(t["prior_rec"],t["prior_clock"])]]
    selected=[s for s in scores if s["variant"]=="fs07"]
    return dict(parent_recordings=len(set(r["recording"] for r in rows)),parent_clocks=len(rows),
                target_scans=len({s["recording"] for s in selected}),target_clocks=len(selected),
                target_frames=sum(s["frames"] for s in selected),spacecraft=len(set(s["spacecraft"] for s in selected)),
                fold_updates=len(traces),fold_same_catalog_association=len(tagged),
                gap_percentiles_s=np.percentile([t["interval_s"] for t in traces],[0,50,100]).tolist(),
                results=results)


if __name__ == "__main__":
    rows = [r for r in bits.readcsv(ARCHIVE/"frames/coverage.csv") if int(r["paired"])]
    rows.sort(key=lambda r:(int(r["midpoint_utc_ns"]),r["recording"],int(r["clock"])))
    for row in rows:
        row["state"] = pack(row)
    filtered, traces = filter_scans(rows)
    bits.writecsv(OUT/"links.csv",traces)
    links = defaultdict(set)
    for t in traces:
        links[t["recording"],t["clock"]].add(t["fold"])
    scores=grade(rows,filtered,links)
    bits.writecsv(OUT/"scores.csv",scores)
    out=summarize(scores,traces,rows)
    (OUT/"summary.json").write_text(json.dumps(out,indent=2)+"\n")
    print(json.dumps({k:v for k,v in out.items() if k!="results"}))
    for name,s in out["results"].items():
        print(name,s["median"],s["p90"],s["improved"],s["all_agreement"][0],s["mid_agreement"][0])
