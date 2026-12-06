"""Offline finite trajectory mixture using frozen random-fold FULLSAMP07 proposals.

Weights use protected-family eligibility and the released training score. The
temperature is fixed before reading outcomes. The scores are composite RF
scores, so these weights express relative support, not calibrated probabilities.
"""

import csv
import hashlib
import json
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent
RESEARCH = OUT.parent.parent
ARCHIVE = RESEARCH / "20261205-fullsamp07-alternate"
CAUSAL = RESEARCH / "20261205-fullsamp07-causal/frames"
BITS = np.arange(64, dtype=np.uint64)
TEMPERATURE = 1 / 16
MODELS = ("fullsamp07", "candidate_mixture")


def load_table(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def save_table(path, rows):
    with path.open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def vector_trajectory(states, delta):
    t = delta[:, None]
    p = states[:, None, 0] + t * states[:, None, 1] + 0.5 * t * t * states[:, None, 2]
    v = states[:, None, 1] + t * states[:, None, 2]
    return p, v


def weights_and_candidates(archive, fold):
    states = archive["states"][[6, 7, 8, 1, 9, 10, 11], fold]
    scores = archive["raw_scores"][fold]
    winner = archive["selected"][fold]
    np.testing.assert_equal(states[winner], archive["states"][4, fold])
    allowed = np.flatnonzero(archive["eligible"][fold])
    assert winner in allowed and scores[winner] == np.max(scores[allowed])
    ordered = sorted(allowed, key=lambda i: -scores[i])
    unique = []
    for index in ordered:
        if not any(np.array_equal(states[index], states[i]) for i in unique):
            unique.append(index)
    weights = np.exp((scores[unique] - scores[winner]) / TEMPERATURE)
    weights /= weights.sum()
    return states[winner], states[unique], weights


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evaluate(row, roster):
    name = roster["name"]
    sealed = ARCHIVE / "clocks" / name
    path = CAUSAL / "parts" / (Path(name).stem + ".csv")
    records = load_table(path)
    count = len(records)
    columns = ["counter8", "fold", "time_s", "pos7_m", "vel7_mps"]
    columns.extend(f"truth_{a}_m" for a in "xyz")
    columns.extend(f"truth_v{a}_mps" for a in "xyz")
    truth = {key: np.array([r[key] for r in records], dtype=int if key in ("counter8", "fold") else float)
             for key in columns}
    assert count == int(row["paired"])
    ctr = truth["counter8"]
    with np.load(sealed) as archive, np.load(roster["native_path"]) as raw, np.load(roster["rf_path"]) as alt:
        for item in ("slot", "fold", "time_s", "counter8"):
            np.testing.assert_array_equal(raw[item], archive[item])
            np.testing.assert_array_equal(alt[item], archive[item])
        assert str(archive["native_sha"]) == sha(Path(roster["native_path"])) == roster["native_sha"]
        assert str(archive["rf_sha"]) == sha(Path(roster["rf_path"])) == roster["rf_sha"]
        pick = np.searchsorted(raw["counter8"], ctr)
        assert np.array_equal(raw["counter8"][pick], ctr)
        assert np.all(archive["clean"][pick])
        folds = raw["fold"][pick]
        assert np.array_equal(folds, truth["fold"])
        time = raw["time_s"][pick]
        np.testing.assert_array_equal(time, truth["time_s"])
        readers = (raw["soft"][pick, 0], alt["sss_bounded"][pick])
        measured = readers[0] < 0
        qualified = ((readers[1] < 0) == measured) & (np.abs(readers[0]) >= 0.55) & (np.abs(readers[1]) >= 0.55)
        positions = np.empty((2, count, 3))
        velocities = np.empty_like(positions)
        matches = np.zeros((2, 4, 3, 64), dtype=np.int64)
        changes = np.zeros((2, 4, 3, 64), dtype=np.int64)
        details = []
        for fold in np.unique(folds):
            test = folds == fold
            winner, candidates, weights = weights_and_candidates(archive, fold)
            dt = time[test] - 0.5
            pp, vv = vector_trajectory(candidates, dt)
            p0, v0 = vector_trajectory(winner[None], dt)
            positions[0, test], velocities[0, test] = p0[0], v0[0]
            # Offset arithmetic keeps identical candidates bit-exact for the control.
            positions[1, test] = p0[0] + np.einsum("n,ntd->td", weights, pp - p0)
            velocities[1, test] = v0[0] + np.einsum("n,ntd->td", weights, vv - v0)
            bits = ((np.ascontiguousarray(pp).view("<u8")[..., None] >> BITS) & 1).astype(bool)
            base = ((np.ascontiguousarray(p0[0]).view("<u8")[..., None] >> BITS) & 1).astype(bool)
            prob = np.einsum("n,ntdb->tdb", weights, bits)
            mixture = np.where(np.abs(prob - 0.5) > 1e-12, prob > 0.5, base)
            yes = qualified[test]
            check = measured[test]
            a = (base[:, None] == check) & yes
            b = (mixture[:, None] == check) & yes
            matches += np.stack((a.sum(axis=0), b.sum(axis=0)))
            changes += np.stack(((b & ~a).sum(axis=0), (a & ~b).sum(axis=0)))
            state = winner + np.einsum("n,nad->ad", weights, candidates - winner)
            details.append(dict(recording=row["recording"], clock=int(row["clock"]), fold=int(fold),
                                held_frames=int(test.sum()), candidate_count=len(weights),
                                effective_count=float(1 / (weights @ weights)), top_weight=float(weights.max()),
                                mean_to_winner_position_m=float(np.linalg.norm(state[0]-winner[0])),
                                mean_to_winner_velocity_mps=float(np.linalg.norm(state[1]-winner[1])),
                                mean_state=state.tolist(), baseline_state=winner.tolist()))
    result = dict(recording=row["recording"], clock=int(row["clock"]), cycle=row["cycle"], norad=int(row["norad"]),
                  tuning=roster["tuning"], held_frames=count)
    for key, band in (("all", slice(None)), ("low", slice(0,16))):
        for place in range(4):
            result[f"{key}_{place}_n"] = int(qualified[:,place,:,band].sum())
            result[f"{key}_{place}_net"] = int(np.diff(matches[:,place,:,band].sum(axis=(1,2)))[0])
    errors = []
    for key, predictions, truth_cols, archive_key in (
        ("pos_m", positions, [f"truth_{a}_m" for a in "xyz"], "pos7_m"),
        ("vel_mps", velocities, [f"truth_v{a}_mps" for a in "xyz"], "vel7_mps"),
    ):
        residual = predictions - np.column_stack([truth[k] for k in truth_cols])
        error = np.linalg.norm(residual, axis=2)
        np.testing.assert_allclose(error[0], truth[archive_key], rtol=0, atol=3e-8)
        errors.append(error)
        for model, values in zip(MODELS, error, strict=True):
            result[f"{model}_{key}"] = float(np.median(values))
    return result, details, matches, qualified.sum(0), changes, np.stack(errors)


def summarize(clock_rows, folds, counts, qualified, changes, scan_rows):
    frame_count = sum(r["held_frames"] for r in clock_rows)
    summary = dict(method="finite training-conditioned candidate mixture", score_temperature=TEMPERATURE,
                   comparison="identical randomly held clean frames in the causal archive",
                   scans=len(scan_rows), clocks=len(clock_rows), cycles=len({r["cycle"] for r in clock_rows}),
                   folds=len(folds), frames=frame_count, candidate_spacecraft=len({r["norad"] for r in clock_rows}),
                   multi_candidate_folds=sum(r["candidate_count"]>1 for r in folds),
                   median_effective_count=float(np.median([r["effective_count"] for r in folds])),
                   metrics={}, bits={})
    for key in ("pos_m", "vel_mps"):
        old, new = np.asarray([[r[f"{model}_{key}"] for r in scan_rows] for model in MODELS])
        delta = new - old
        summary["metrics"][key]=dict(zip(MODELS, np.median([old,new],axis=1).tolist()))
        summary["metrics"][key].update(paired_median=float(np.median(delta)),
                                       paired_p10_p90=np.percentile(delta,[10,90]).tolist(),
                                       maximum_change=float(delta.max()),minimum_change=float(delta.min()),
                                       improved=int((delta < -1e-6).sum()),degraded=int((delta > 1e-6).sum()),
                                       ties=int((abs(delta)<=1e-6).sum()))
    ranges={"all":slice(0,64),"low_0_15":slice(0,16),"high_48_63":slice(48,64)}
    for band, bits in ranges.items():
        for placement in range(4):
            denominator=qualified[placement,:,bits].sum(axis=1)
            hit=counts[:,placement,:,bits].sum(axis=2)
            diff=changes[:,placement,:,bits].sum(axis=2)
            summary["bits"][f"{band}_placement_{placement}"]=dict(
                qualified=denominator.tolist(),winner_hits=hit[0].tolist(),mixture_hits=hit[1].tolist(),
                gain=diff[0].tolist(),loss=diff[1].tolist(),
                agreement_pct=(hit/denominator*100).tolist())
    return summary


def main():
    roster={(r["recording"],r["clock"]):r for r in load_table(ARCHIVE/"roster.csv")}
    rows=[r for r in load_table(CAUSAL/"coverage.csv") if r["cohort"]=="prior" and int(r["paired"])>0]
    counts=np.zeros((2,4,3,64),dtype=np.int64)
    qualified=np.zeros((4,3,64),dtype=np.int64)
    changes=np.zeros_like(counts)
    clock_rows,folds=[],[]
    scan_errors={}
    for i,row in enumerate(rows):
        result,details,a,b,c,e=evaluate(row,roster[(row["recording"],row["clock"])])
        clock_rows.append(result)
        folds.extend(details)
        counts+=a
        qualified+=b
        changes+=c
        scan_errors.setdefault(row["recording"],[]).append(e)
        if i % 25 == 0:
            print(i+1,"/",len(rows),flush=True)
    scan_rows=[]
    for recording, shards in scan_errors.items():
        q=np.concatenate(shards,axis=2)
        scan={"recording":recording,"held_frames":q.shape[2]}
        for j,key in enumerate(("pos_m","vel_mps")):
            for k,model in enumerate(MODELS):
                scan[f"{model}_{key}"]=float(np.median(q[j,k]))
        scan_rows.append(scan)
    summary=summarize(clock_rows,folds,counts,qualified,changes,scan_rows)
    np.savez_compressed(OUT/"bit-counts.npz",hits=counts,qualified=qualified,gains_losses=changes)
    save_table(OUT/"clocks.csv",clock_rows)
    save_table(OUT/"scans.csv",scan_rows)
    (OUT/"fold-states.json").write_text(json.dumps(folds,separators=(",",":")))
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps({k:v for k,v in summary.items() if k!="bits"}))


if __name__=="__main__":
    main()
