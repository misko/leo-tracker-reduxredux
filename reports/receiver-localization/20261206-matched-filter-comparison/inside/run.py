"""Compare filters on the same physical held frames in each existing recording."""
import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
from scipy.special import softmax

OUT = Path(__file__).resolve().parent
PREV = OUT.parents[1] / "20261206-within-second-filters"
sys.path.insert(0, str(PREV/"kalman"))
import local
import evaluate as kalman

spec = importlib.util.spec_from_file_location("particle", PREV/"particles/evaluate.py")
particle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(particle)

METHODS = (*kalman.MODELS, "frozen_bank", "pf_forward", "pf_smooth", "fullsamp07_prior_quarters")
BANDS = (slice(None),slice(0,16),slice(16,43),slice(43,64))
MODE = {name:i for i,name in enumerate(METHODS)}


def save(path, rows):
    with path.open("w") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def weight_update(logw, signs, soft):
    observed = np.clip(soft[:,0,:,16:43].mean(axis=0),-1,1)
    den = np.abs(observed).sum()
    if den:
        logw += 2*np.einsum("nab,ab->n",1.-2*signs[...,16:43],observed)/den
        logw -= np.max(logw)


def vote(signs, w):
    prob = np.einsum("n,nab->ab",w,signs)
    return np.where(abs(prob-.5)>1e-12, prob>.5, signs[np.argmax(w)])


def compare(r):
    dest = OUT/"outputs"/r["name"]
    if dest.exists():
        return
    obs, soft, original = local.load(r)
    t, folds = obs["time_s"], obs["fold"]
    block = (t*4).astype(int)
    n = len(t)
    positions = np.full((len(METHODS),n,6), np.nan)
    votes = np.zeros((len(METHODS),n,3,64), bool)
    for f in range(4):
        training = obs["clean"] & (folds!=f)
        held = obs["clean"] & (folds==f)
        with np.load(PREV/"kalman/local"/(r["name"][:-4]+f"-f{f}.npz")) as cache:
            quarters = cache["states"]
        ekf, rts, _, _ = kalman.fuse(quarters)
        for q in range(4):
            take = held & (block==q)
            u = t[take]-(q+.5)/4
            positions[0,take] = kalman.orbit(original[f].ravel(), t[take]-.5)
            if np.isfinite(quarters[q]).all():
                positions[1,take] = kalman.orbit(quarters[q].ravel(), u)
            old = np.flatnonzero(np.isfinite(quarters[:q,0,0]))
            if len(old):
                j = old[-1]
                positions[2,take] = kalman.orbit(quarters[j].ravel(),t[take]-(j+.5)/4)
            for m,state in ((3,ekf),(4,rts)):
                if np.isfinite(state[q]).all():
                    positions[m,take] = kalman.orbit(state[q],u)
            prior = training & (block<q)
            if prior.sum() >= 18 and take.any():
                # Same released path and midpoint convention, with future rows removed.
                trial = local.selector.fit(r["recording"], t[prior]-.5,
                    np.rint(t[prior]*480e6).astype("i8")//480000,soft[prior])
                if trial["winner"]>=0:
                    state = trial["states"][trial["winner"]]
                    positions[MODE["fullsamp07_prior_quarters"],take] = kalman.orbit(state.ravel(),t[take]-.5)
        warm = np.flatnonzero(training)[:48]
        if len(warm)!=48:
            continue
        fitted = particle.fullsamp07_alternate.fit(r["recording"],t[warm]-.5,
            np.rint(t[warm]*480e6).astype("i8")//480000, soft[warm])
        if fitted["winner"]<0:
            continue
        bank, w0, _ = particle.particles(fitted,np.mean(t[warm]))
        logw = np.log(np.maximum(w0,1e-300))
        after = obs["clean"] & (np.arange(n)>warm[-1])
        for i in np.flatnonzero(after):
            p,v = particle.state_at(bank,t[i])
            signs = particle.bits_of(p)
            if training[i]:
                weight_update(logw,signs,soft[i])
            else:
                for name,w in (("frozen_bank",w0),("pf_forward",softmax(logw))):
                    j = np.argmax(w)
                    positions[MODE[name],i] = np.r_[p[j],v[j]]
                    votes[MODE[name],i] = vote(signs,w)
        wfinal = softmax(logw)
        for i in np.flatnonzero(held & after):
            p,v = particle.state_at(bank,t[i])
            j = np.argmax(wfinal)
            positions[MODE["pf_smooth"],i] = np.r_[p[j],v[j]]
            votes[MODE["pf_smooth"],i] = vote(particle.bits_of(p),wfinal)
    for name in (*kalman.MODELS,"fullsamp07_prior_quarters"):
        j = MODE[name]
        votes[j] = particle.bits_of(positions[j,:,:3])
    oracle = local.read(local.CAUSAL/"parts"/(r["name"][:-4]+".csv"))
    indices = np.searchsorted(obs["slot"], [int(o["slot"]) for o in oracle])
    for field in ("fold","slot","counter8","time_s"):
        vals = [float(o[field]) if field=="time_s" else int(o[field]) for o in oracle]
        np.testing.assert_array_equal(obs[field][indices], vals)
    cols = [f"truth_{ax}_m" for ax in "xyz"] + [f"truth_v{ax}_mps" for ax in "xyz"]
    truth = np.array([[float(o[c]) for c in cols] for o in oracle])
    np.testing.assert_array_equal(positions[0,indices,:3],[[float(o[f"p7_{ax}_m"]) for ax in "xyz"] for o in oracle])
    availability = np.isfinite(positions[:,indices]).all(2)
    prev_common = availability[:5].all(0)
    common = availability[:-1].all(0)
    i = indices[common]
    qualified = (np.signbit(soft[i,0])==np.signbit(soft[i,1])) & (np.abs(soft[i,0])>=.55) & (np.abs(soft[i,1])>=.55)
    observed = np.signbit(soft[i,0])
    hit = qualified[None] & (votes[:,i,None] == observed)
    counts = np.stack([hit[...,b].sum((3,4)) for b in BANDS],axis=-1).astype("i4")
    total = np.stack([qualified[...,b].sum((2,3)) for b in BANDS],axis=-1).astype("i4")
    delta = positions[:,i]-truth[None,common]
    errors = np.stack([np.linalg.norm(delta[:,:,:3],axis=2),np.linalg.norm(delta[:,:,3:],axis=2)],axis=2)
    np.testing.assert_allclose(errors[0],[[float(o["pos7_m"]),float(o["vel7_mps"])] for o,c in zip(oracle,common) if c],atol=2e-8,rtol=0)
    # Check exact parity against the previous EKF evaluation before the additional PF mask.
    expected = {a["model"]:a for a in local.read(PREV/"kalman/per-scan.csv") if a["recording"]==r["recording"]}
    k = indices[prev_common]
    q = (np.signbit(soft[k,0])==np.signbit(soft[k,1])) & (np.abs(soft[k,0])>=.55) & (np.abs(soft[k,1])>=.55)
    for j,name in enumerate(kalman.MODELS):
        h = (q & (votes[j,k,None] == np.signbit(soft[k,0]))).sum((0,2,3))
        np.testing.assert_array_equal(h,[int(expected[name][f"all{pl}_hits"]) for pl in range(4)])
    old_pf = PREV/"particles/outputs"/r["name"]
    if old_pf.exists():
        with np.load(old_pf) as pfo:
            jj = np.argsort(pfo["held_slots"])
            old_slots = pfo["held_slots"][jj]
            kk = jj[np.searchsorted(old_slots, obs["slot"][i])]
            np.testing.assert_array_equal(pfo["held_slots"][kk],obs["slot"][i])
            np.testing.assert_array_equal(pfo["per_frame"][kk,4:].T,counts[[0,MODE["frozen_bank"],MODE["pf_forward"]],:,0,0])
            np.testing.assert_allclose(pfo["errors"][kk].transpose(2,0,1),errors[[0,MODE["frozen_bank"],MODE["pf_forward"]]],atol=2e-8,rtol=0)
    np.savez_compressed(dest, models=METHODS, errors=errors, counts=counts,total=total,slot=obs["slot"][i],fold=folds[i],
                        time=t[i],counter8=obs["counter8"][i],native=len(indices),available=availability.sum(1),
                        prior_common=prev_common.sum(),prefix_available=availability[-1,common],pf_parity=old_pf.exists())


def summary(roster):
    rows, raw, cov = [], [], []
    for r in roster:
        with np.load(OUT/"outputs"/r["name"]) as z:
            cov.append(dict(recording=r["recording"],native=int(z["native"]),prior_common=int(z["prior_common"]),
                            matched=len(z["slot"]),prefix_matched=int(z["prefix_available"].sum()),pf_parity=bool(z["pf_parity"])))
            for k,name in enumerate(METHODS):
                keep = z["prefix_available"] if k==MODE["fullsamp07_prior_quarters"] else np.ones(len(z["slot"]),bool)
                total = z["total"][keep].sum(0)
                h = z["counts"][k,keep].sum(0)
                err = np.median(z["errors"][k,keep],axis=0)
                s = dict(recording=r["recording"],method=name,frames=int(keep.sum()),position_m=err[0],velocity_mps=err[1])
                for pl in range(4):
                    for band in range(4):
                        s[f"hit{pl}_{band}"] = int(h[pl,band]); s[f"qualified{pl}_{band}"] = int(total[pl,band])
                rows.append(s)
                raw.append([k,err,h,total])
    save(OUT/"per-scan.csv",rows); save(OUT/"coverage.csv",cov)
    assert all(r["prefix_matched"]==r["matched"] for r in cov), "separate prefix comparison required"
    rng = np.random.default_rng(19710)
    draws = rng.integers(0,len(roster),(5000,len(roster)))
    out = dict(scans=len(roster), native=sum(r["native"] for r in cov), prior_common=sum(r["prior_common"] for r in cov),
               matched=sum(r["matched"] for r in cov), archive_pf_parity_scans=sum(r["pf_parity"] for r in cov),methods={},paired={})
    packed={}
    for i,name in enumerate(METHODS):
        entries=[e for e in raw if e[0]==i]
        errors,hits,den=[np.stack([e[j] for e in entries]) for j in (1,2,3)]
        packed[name]=errors,hits,den
        rates = 100 * hits.sum(0)/den.sum(0)
        out["methods"][name]=dict(held_sign_agreement_pct=float(rates[0,0]),mid_agreement_pct=float(rates[0,2]),
             low_agreement_pct=float(rates[0,1]),wrong_pct=rates[1:,0].tolist(),qualified=int(den.sum(0)[0,0]),
             median_position_m=float(np.median(errors[:,0])),median_velocity_mps=float(np.median(errors[:,1])),
             p90_position_m=float(np.quantile(errors[:,0],.9)),p90_velocity_mps=float(np.quantile(errors[:,1],.9)))
    for a,b in (("pf_forward","frozen_bank"),("ekf_prior","prior_quarter"),("pf_forward","ekf_prior"),("pf_forward","fullsamp07"),
                ("ekf_prior","fullsamp07"),("pf_smooth","fullsamp07"),("rts","fullsamp07"),("ekf_prior","fullsamp07_prior_quarters")):
        ea,ha,den=packed[a]; eb,hb,db=packed[b]
        np.testing.assert_array_equal(den,db)
        sign=100*(ha-hb)[draws,:,:,].sum(1)/den[draws].sum(1)
        err=np.median(ea[draws],axis=1)-np.median(eb[draws],axis=1)
        out["paired"][f"{a}-minus-{b}"]=dict(agreement_pp_95=np.quantile(sign[:,0,0],[.025,.975]).tolist(),
            control_adjusted_agreement_pp_95=np.quantile(sign[:,0,0]-sign[:,1:,0].mean(1),[.025,.975]).tolist(),
            median_error_change_95=np.quantile(err,[.025,.975],axis=0).tolist())
    (OUT/"summary.json").write_text(json.dumps(out,indent=2)+"\n")
    print(out["matched"],out["methods"],flush=True)


if __name__=="__main__":
    roster = local.read(PREV/"kalman/roster.csv")
    if len(sys.argv)>1:
        for row in roster[int(sys.argv[1])::int(sys.argv[2])]:
            compare(row); print(row["name"],flush=True)
    else:
        (OUT/"outputs").mkdir(exist_ok=True)
        workers=4
        procs=[subprocess.Popen([sys.executable,__file__,str(i),str(workers)]) for i in range(workers)]
        assert all(exit_code==0 for exit_code in [p.wait() for p in procs])
        summary(roster)
