"""Paired orbit-prior candidate selection and frozen random-frame evaluation."""

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT.parent / "particles"))
import particle_evaluation as particles
sys.path.insert(0, str(OUT.parent / "kalman"))
import run as kalman

BANDS = {"all": slice(None), "low_0_15": slice(0, 16), "mid_16_42": slice(16, 43)}
LABELS = ["target", "following_symbol", "displaced_342us", "displaced_620us"]


def epoch_sigma(row):
    return (int(row["hi_utc_ns"]) - int(row["lo_utc_ns"])) * 0.5e-9 / np.sqrt(3.0)


def select(row, archive, predecessor, link, prior_row):
    fold = int(link["fold"])
    states = archive["states"][[6, 7, 8, 1, 9, 10, 11], fold]
    winner = int(archive["selected"][fold])
    scores = archive["raw_scores"][fold]
    eligible = np.flatnonzero(archive["eligible"][fold])
    np.testing.assert_equal(states[winner], archive["states"][4, fold])
    assert scores[winner] == np.max(scores[eligible])
    prior_state = predecessor["states"][4, fold, :2].ravel()
    interval = (int(row["midpoint_utc_ns"]) - int(prior_row["midpoint_utc_ns"])) * 1e-9
    assert np.isclose(interval, float(link["interval_s"]), rtol=0, atol=1e-8)
    x, covariance = kalman.propagate(prior_state, kalman.noise(prior_state, epoch_sigma(prior_row)), interval)
    reference = states[winner, :2].ravel()
    covariance += kalman.noise(reference, epoch_sigma(row))
    distinct = [winner]
    for idx in eligible:
        if scores[idx] >= scores[winner]-0.01 and not any(np.array_equal(states[idx], states[j]) for j in distinct):
            distinct.append(int(idx))
    delta = states[distinct, :2].reshape(-1, 6) - x
    distances = np.sqrt((delta * np.linalg.solve(covariance, delta.T).T).sum(axis=1))
    i = np.argmin(distances)
    choice = distinct[i] if distances[i] < distances[0]*0.5 else winner
    detail = dict(recording=row["recording"], clock=int(row["clock"]), fold=fold,
                  prior_rec=link["prior_rec"], prior_clock=int(link["prior_clock"]),
                  eligible=len(eligible), near_distinct=len(distinct), winner=winner, selection=choice,
                  chosen_dist=float(distances[distinct.index(choice)]), winner_dist=float(distances[0]),
                  best_dist=float(distances[i]), train_gap=float(scores[winner]-scores[choice]))
    return states[[winner, choice]], detail


def main():
    cov = {(r["recording"],r["clock"]):r for r in particles.load_table(particles.CAUSAL/"coverage.csv") if int(r["paired"])}
    roster = {(r["recording"],r["clock"]):r for r in particles.load_table(particles.ARCHIVE/"roster.csv")}
    traces = particles.load_table(OUT.parent/"kalman/links.csv")
    grouped = defaultdict(list)
    for link in traces:
        key = (link["recording"],link["clock"])
        pkey = (link["prior_rec"],link["prior_clock"])
        if key in roster and pkey in roster:
            grouped[key].append(link)
    totals = np.zeros((2,4,3,64),dtype="i8")
    changes = np.zeros_like(totals)
    qualified = np.zeros((4,3,64),dtype="i8")
    details = []
    clock_errors = defaultdict(list)
    for key, links in grouped.items():
        row = cov[key]
        r = roster[key]
        name = r["name"]
        frames = particles.load_table(particles.CAUSAL/"parts"/(Path(name).stem+".csv"))
        with np.load(particles.ARCHIVE/"clocks"/name) as archive, np.load(r["native_path"]) as raw, np.load(r["rf_path"]) as other:
            for field in ("slot","fold","time_s","counter8"):
                np.testing.assert_equal(raw[field], archive[field])
                np.testing.assert_equal(other[field], archive[field])
            assert particles.sha(Path(r["native_path"]))==r["native_sha"]==str(archive["native_sha"])
            assert particles.sha(Path(r["rf_path"]))==r["rf_sha"]==str(archive["rf_sha"])
            errs=[]
            for link in links:
                fold=int(link["fold"])
                pkey=link["prior_rec"],link["prior_clock"]
                with np.load(particles.ARCHIVE/"clocks"/roster[pkey]["name"]) as pred:
                    states, detail = select(row,archive,pred,link,cov[pkey])
                test = [fr for fr in frames if int(fr["fold"])==fold]
                ctr = [int(fr["counter8"]) for fr in test]
                pick = np.searchsorted(raw["counter8"],ctr)
                np.testing.assert_equal(raw["counter8"][pick],ctr)
                assert np.all(archive["clean"][pick]) and np.all(raw["fold"][pick]==fold)
                time=raw["time_s"][pick]
                np.testing.assert_equal(time, [float(fr["time_s"]) for fr in test])
                pp,vv=particles.vector_trajectory(states,time-0.5)
                observed=raw["soft"][pick,0]
                second=other["sss_bounded"][pick]
                yes=((observed<0)==(second<0))&(abs(observed)>=.55)&(abs(second)>=.55)
                bits=((np.ascontiguousarray(pp).view("<u8")[...,None]>>particles.BITS)&1).astype(bool)
                hits=(bits[:,:,None]==(observed[None]<0))&yes[None]
                totals+=hits.sum(axis=1)
                qualified+=yes.sum(axis=0)
                gain=(hits[1]&~hits[0]).sum(axis=0)
                loss=(hits[0]&~hits[1]).sum(axis=0)
                changes+=np.stack((gain,loss))
                report=[]
                for predvec, cols, orig in ((pp,[f"truth_{a}_m" for a in "xyz"],"pos7_m"),(vv,[f"truth_v{a}_mps" for a in "xyz"],"vel7_mps")):
                    truth=np.array([[float(fr[col]) for col in cols] for fr in test])
                    error=np.linalg.norm(predvec-truth,axis=2)
                    np.testing.assert_allclose(error[0],[float(fr[orig]) for fr in test],rtol=0,atol=3e-8)
                    report.append(error)
                errs.append(np.stack(report))
                detail.update(frames=len(pick),gained=int(gain[0].sum()),lost=int(loss[0].sum()))
                details.append(detail)
            clock_errors[key[0]].append(np.median(np.concatenate(errs,axis=2),axis=2))
    scans = []
    for key, perclock in clock_errors.items():
        e=np.median(perclock,axis=0)
        scans.append(dict(recording=key,fs07_pos_m=e[0,0],hybrid_pos_m=e[0,1],fs07_vel_mps=e[1,0],hybrid_vel_mps=e[1,1]))
    metrics={}
    for what in ("pos_m","vel_mps"):
        old,new=np.array([[s[f"{v}_{what}"] for s in scans] for v in ("fs07","hybrid")])
        diff=new-old
        metrics[what]=dict(baseline_median=float(np.median(old)),hybrid_median=float(np.median(new)),
                           median_paired_delta=float(np.median(diff)),lower=int((diff < -1e-6).sum()),higher=int((diff>1e-6).sum()))
    bitstats={}
    for name,sl in BANDS.items():
        bitstats[name]={}
        for j,place in enumerate(LABELS):
            counts=totals[:,j,:,sl].sum(axis=-1)
            den=qualified[j,:,sl].sum(axis=-1)
            g,l=changes[:,j,:,sl].sum(axis=-1)
            bitstats[name][place]=dict(qualified=den.tolist(),fs07=counts[0].tolist(),hybrid=counts[1].tolist(),
                                       gained=g.tolist(),lost=l.tolist(),net=(g-l).tolist())
    output=dict(all_linked_folds=len(traces),linked_folds_with_candidate_archives=len(details),
                total_linked_scans=len({r["recording"] for r in traces}),historical_scans=len(scans),
                historical_clocks=len(grouped),test_frames=sum(r["frames"] for r in details),
                multiple_eligible_folds=sum(r["eligible"]>1 for r in details),
                near_distinct_folds=sum(r["near_distinct"]>1 for r in details),
                switched_folds=sum(r["winner"]!=r["selection"] for r in details),
                switched_frames=sum(r["frames"] for r in details if r["winner"]!=r["selection"]),
                metrics=metrics,bits=bitstats)
    particles.save_table(OUT/"folds.csv",details)
    particles.save_table(OUT/"scans.csv",scans)
    (OUT/"summary.json").write_text(json.dumps(output,indent=2)+"\n")
    np.savez_compressed(OUT/"bit-counts.npz",hits=totals,qualified=qualified,gains_losses=changes)
    print(json.dumps({k:v for k,v in output.items() if k!="bits"}))
    print(json.dumps(output["bits"]["all"]["target"]))

if __name__=="__main__":
    main()
