"""Matched physical-frame PF replay with new populations at 750 ms and clip end."""
import json
import sys
from dataclasses import dataclass

import numpy as np
from scipy.special import logsumexp, softmax

from fresh import OUT, OLD, baseline, local, quarter3, rows, sweep
from sweep import particle


ARMS = {
    "previous": (0, 0),
    "750ms_mix": (.5, 0),
    "750ms_replace": (1, 0),
    "1s_mix": (0, .5),
    "1s_replace": (0, 1),
    "750ms_mix_1s_mix": (.5, .5),
}


@dataclass
class Belief:
    prob: np.ndarray
    peak_mass: np.ndarray
    peak_bits: np.ndarray
    errors: np.ndarray
    evidence: np.ndarray

    def take(self, k):
        return Belief(*(v[k] for v in vars(self).values()))

    def set(self, k, other):
        for name, values in vars(other).items():
            getattr(self, name)[k] = values


def mix(old, new, mass):
    if mass == 0 or new is None:
        return old
    if mass == 1:
        return new
    logweights = np.column_stack((np.log1p(-mass) + old.evidence, np.log(mass) + new.evidence))
    weights = softmax(logweights, axis=1)
    w0, w1 = weights.T
    p0, p1 = w0*old.peak_mass, w1*new.peak_mass
    choose = p1 > p0
    return Belief(w0[:,None,None]*old.prob + w1[:,None,None]*new.prob,
        np.maximum(p0,p1), np.where(choose[:,None,None],new.peak_bits,old.peak_bits),
        np.where(choose[:,None],new.errors,old.errors), logsumexp(logweights,axis=1))


def reset_mass(belief):
    return Belief(belief.prob, belief.peak_mass, belief.peak_bits,
        belief.errors, np.zeros_like(belief.evidence))


def risk(fits, warm, train, held, t, soft, truth):
    center = t[warm].mean()
    states, prior = sweep.bank(fits, center, 1, 3)
    logprior = np.log(np.maximum(prior,1e-300))
    updates = np.flatnonzero(train & (np.arange(len(t)) > warm[-1]))
    cumulative = np.zeros((len(updates)+1,len(states)))
    for j in range(0,len(updates),32):
        k = updates[j:j+32]
        p, _ = sweep.forecast(states,t[k],center,"orbital")
        obs = np.clip(soft[k,:,0,:,16:43].mean(1),-1,1)
        bits = particle.bits_of(p)[...,16:43]
        den = np.abs(obs).sum((1,2))
        cumulative[j+1:j+len(k)+1] = np.einsum("tnab,tab->tn",1.-2*bits,obs)/np.where(den>0,den,1)[:,None]
    np.cumsum(cumulative, axis=0, out=cumulative)
    cutoff = np.searchsorted(t[updates],.75)
    results = {}
    for phase,beta in (("forward",8),("offline",2)):
        checkpoints = np.searchsorted(updates,held) if phase=="forward" else np.full(len(held),len(updates))
        weights_raw = logprior + beta*cumulative[checkpoints]
        prob = np.empty((len(held),3,64))
        peak_bits = np.empty((len(held),3,64),bool)
        errors = np.empty((len(held),2))
        weights = softmax(weights_raw,axis=1)
        peak = weights.argmax(1)
        for j in range(0,len(held),24):
            sl = slice(j,j+24)
            k = held[sl]
            p,v = sweep.forecast(states,t[k],center,"orbital")
            bits = particle.bits_of(p)
            prob[sl] = np.einsum("tn,tnab->tab",weights[sl], bits)
            ix = (np.arange(len(k)), peak[sl])
            peak_bits[sl] = bits[ix]
            errors[sl] = np.column_stack([np.linalg.norm(p[ix]-truth[k,:3],axis=1),
                np.linalg.norm(v[ix]-truth[k,3:],axis=1)])
        evidence = logsumexp(weights_raw,axis=1)-logsumexp(logprior+beta*cumulative[cutoff])
        results[phase] = Belief(prob,weights.max(1),peak_bits,errors,evidence)
    return results


def measure(candidate, soft):
    q = (np.signbit(soft[:,0])==np.signbit(soft[:,1])) & (abs(soft[:,0])>=.55) & (abs(soft[:,1])>=.55)
    observed = np.signbit(soft[:,0])
    bits = np.where(abs(candidate.prob-.5)>1e-12,candidate.prob>.5,candidate.peak_bits)
    hits = q & (bits[:,None]==observed)
    bs = (q[:,0]*(candidate.prob-observed[:,0])**2).sum((1,2))
    return np.column_stack((hits.sum((2,3)), hits[:,0,:,16:43].sum((1,2)),
        hits[:,0,:,:16].sum((1,2)),bs,candidate.errors))


def full_fits(archive, f):
    inds = [6,7,8,1,9,10,11]
    fits = dict(states=archive["states"][inds,f],winner=archive["selected"][f],
                eligible=archive["eligible"][f],raw_scores=archive["raw_scores"][f])
    i = int(fits["winner"])
    if i < 0:
        return None
    assert fits["eligible"][i]
    np.testing.assert_array_equal(fits["states"][i],archive["states"][4,f])
    return fits


def evaluate(r, role):
    obs, soft, _ = local.load(r)
    t, fold, clean = obs["time_s"],obs["fold"],obs["clean"]
    with np.load(sweep.MATCH/"outputs"/r["name"]) as z:
        ids = np.searchsorted(obs["slot"],z["slot"])
        np.testing.assert_array_equal(fold[ids],z["fold"])
        np.testing.assert_array_equal(obs["counter8"][ids],z["counter8"])
        total = z["total"].sum(0)
    target = local.read(local.CAUSAL/"parts"/(r["name"][:-4]+".csv"))
    ref = np.searchsorted(obs["slot"],[int(k["slot"]) for k in target])
    cols = [*[f"truth_{a}_m" for a in "xyz"],*[f"truth_v{a}_mps" for a in "xyz"]]
    truth = np.full((len(t),6),np.nan)
    truth[ref] = [[float(k[c]) for c in cols] for k in target]
    assert np.isfinite(truth[ids]).all()
    arrays = {(phase,name):np.full((len(ids),9),np.nan) for phase in sweep.PHASES
        for name,(mid,end) in ARMS.items() if phase=="offline" or end==0}
    availability = {"mid_forward":0,"mid_offline":0,"end_offline":0}
    with np.load(r["clock_input"]) as archive:
        for f in range(4):
            train = clean & (fold!=f)
            train_ix = np.flatnonzero(train)
            hloc = np.flatnonzero(fold[ids]==f)
            held = ids[hloc]
            first = train_ix[:48]
            old = risk(sweep.load_fits(r,f,48,first,t,soft), first,train,held,t,soft,truth)
            assert (held>first[-1]).all()
            if len(train_ix)>=192:
                warm = train_ix[:192]
                extended = sweep.load_fits(r,f,192,warm,t,soft)
                if int(extended["winner"])>=0:
                    refreshed = risk(extended,warm,train,held,t,soft,truth)
                    ready = held>warm[-1]
                    old["forward"].set(ready,refreshed["forward"].take(ready))
                    old["offline"] = refreshed["offline"]
            late_fits = quarter3(r,f,t,train,soft)
            late = None if late_fits is None else risk(late_fits,late_fits["rows"],train,held,t,soft,truth)
            end = full_fits(archive,f)
            final = None if end is None else risk(end,train_ix,train,held,t,soft,truth)["offline"]
            ready = t[held]>=.75
            availability["mid_forward"] += int(ready.sum()) if late is not None else 0
            availability["mid_offline"] += len(held) if late is not None else 0
            availability["end_offline"] += len(held) if final is not None else 0
            for phase,name in arrays:
                mid_mass, end_mass = ARMS[name]
                score = mix(old[phase], None if late is None else late[phase], mid_mass)
                if phase=="forward" and mid_mass>0 and late is not None:
                    # Fresh population is unavailable until its corresponding RF prefix has closed.
                    score = score.take(slice(None))
                    score.set(~ready,old[phase].take(~ready))
                if end_mass:
                    score = mix(reset_mass(score),final,end_mass)
                arrays[phase,name][hloc] = measure(score,soft[held])
    records = []
    previous = local.read(OLD/role/(r["recording"]+".csv"))
    for (phase,name), vals in arrays.items():
        assert np.isfinite(vals).all()
        result = dict(recording=r["recording"],phase=phase,arm=name,frames=len(ids),
            **{k:vals[:,j].sum() if j<7 else np.median(vals[:,j]) for j,k in enumerate(sweep.FIELDS)},
            **{f"den{k}":total[k,0] for k in range(4)},mid_den=total[0,2],low_den=total[0,1],**availability)
        if name=="previous":
            prefix = "prefix192-scale1-beta" + ("8" if phase=="forward" else "2") + "-shell3-orbital"
            expected = next(row for row in previous if row["phase"]==phase and row["setting"]==prefix)
            for key in sweep.FIELDS:
                np.testing.assert_allclose(result[key],float(expected[key]),atol=2e-8,rtol=0)
        records.append(result)
    return records


if __name__=="__main__":
    role = sys.argv[1]
    if role=="confirmation":
        assert (OUT/"selection.json").is_file()
    dest = OUT/role
    dest.mkdir(exist_ok=True)
    own = [r for r in rows() if r["recording"] in sweep.split_rows(role)]
    for r in own[int(sys.argv[2])::int(sys.argv[3])]:
        baseline.save(dest/(r["recording"]+".csv"),evaluate(r,role))
        print(r["recording"],flush=True)
