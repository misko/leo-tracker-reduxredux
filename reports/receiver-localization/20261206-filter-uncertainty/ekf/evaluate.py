"""Estimate how RF hypothesis spread affects the tuned EKF's held-out signs."""
import json
import sys
from pathlib import Path

import numpy as np
from scipy.stats import chi2

from banks import OUT, sweep

CONFIG = sweep.Settings(*sweep.BASE, inflation=16.)
FLOOR = CONFIG.observation()
SD = np.sqrt(FLOOR.diagonal())
THRESHOLD = chi2.ppf(.95, 6)
ALTERNATIVES = [(p, s) for p in ("close", "all") for s in (.25, 1., 4.)]
BASELINE = ("base", 0.)


def config_key(c):
    return f"{c[0]}-{c[1]:g}"


def candidate_moment(bank, q, mode):
    index = bank["winner"][q]
    states = bank["states"][q, :, :2].reshape(-1,6)
    eligible = bank["eligible"][q].copy()
    if mode == "close":
        scores = bank["scores"][q]
        eligible &= scores >= scores[index] - .01
    offsets = np.unique(states[eligible] - states[index], axis=0)
    norms = np.linalg.norm(offsets / SD, axis=1)
    offsets *= np.minimum(1, 10 / np.maximum(1e-12, norms))[:,None]
    return offsets.T @ offsets / len(offsets), len(offsets)


def filter_quarters(banks, config):
    mode, scale = config
    prior = np.full((4, 6), np.nan)
    filt = prior.copy()
    covs = np.full((4,6,6), np.nan)
    pcovs, transitions = covs.copy(), covs.copy()
    stats = dict(quarters=0, multiple=0, updates=0, rejected=0, innovations=0, covered=0, logp=0.)
    for q, idx in enumerate(banks["winner"]):
        if q and np.isfinite(filt[q-1]).all():
            prior[q], pcovs[q], transitions[q] = sweep.predict(filt[q-1], covs[q-1], .25, CONFIG, True)
            filt[q], covs[q] = prior[q], pcovs[q]
        if idx < 0:
            continue
        z = banks["states"][q, idx, :2].ravel()
        if scale:
            spread, n_unique = candidate_moment(banks, q, mode)
            R = FLOOR + scale * spread
            stats["multiple"] += n_unique > 1
        else:
            R = FLOOR
        stats["quarters"] += 1
        if not np.isfinite(filt[q]).all():
            filt[q], covs[q] = z, R
            continue
        innov = z - prior[q]
        S = pcovs[q] + FLOOR
        d2 = innov @ np.linalg.solve(S, innov)
        sign, logdet = np.linalg.slogdet(S)
        assert sign > 0
        stats["innovations"] += 1
        stats["covered"] += int(d2 <= THRESHOLD)
        stats["logp"] -= float((6*np.log(2*np.pi) + logdet + d2) / 2)
        if sweep.passes(z, prior[q], CONFIG):
            filt[q], covs[q] = sweep.update(z, prior[q], pcovs[q], R, True)
            stats["updates"] += 1
        else:
            stats["rejected"] += 1
    smooth = filt.copy()
    for q in (2,1,0):
        if np.isfinite(prior[q+1]).all():
            gain = np.linalg.solve(pcovs[q+1].T, (covs[q] @ transitions[q+1].T).T).T
            smooth[q] += gain @ (smooth[q+1] - prior[q+1])
    return prior, smooth, stats


def process(row, configs, split):
    obs, soft, _ = sweep.local.load(row)
    with np.load(sweep.PREV / "inside/outputs" / row["name"]) as z:
        slots = z["slot"]
    i = np.searchsorted(obs["slot"], slots)
    np.testing.assert_array_equal(obs["slot"][i], slots)
    t, fold = obs["time_s"][i], obs["fold"][i]
    blocks = (t * 4).astype(int)
    keys, states, _ = sweep.truth_table(row)
    k = np.searchsorted(keys, slots)
    np.testing.assert_array_equal(keys[k], slots)
    scorer = sweep.Score((soft[i,0], soft[i,1]), states[k])
    banks = []
    for f in range(4):
        with np.load(OUT / "banks" / (row["name"][:-4] + f"-f{f}.npz")) as data:
            banks.append(dict(data))
    results = []
    for config in configs:
        X = np.full((2,len(i),6), np.nan)
        totals = {}
        for f, bank in enumerate(banks):
            forecast, smooth, counts = filter_quarters(bank, config)
            for key, value in counts.items():
                totals[key] = totals.get(key, 0) + value
            for q in np.unique(blocks[fold == f]):
                use = (fold == f) & (blocks == q)
                for phase, s in enumerate((forecast[q], smooth[q])):
                    X[phase, use] = sweep.inside.orbit(s, t[use] - (q+.5)/4)
        for idx, phase in enumerate(("inside_forward", "inside_complete")):
            stats = scorer.grade(X[idx])
            words = np.ascontiguousarray(X[idx,:,:3]).view("<u8")
            hits = scorer.qual & ~(words[:,None] ^ scorer.measured)
            for label, mask in (("low",65535),("mid",((1<<43)-1) ^ 65535)):
                stats[label+"_hits"] = int(np.bitwise_count(hits[:,0] & np.uint64(mask)).sum())
                stats[label+"_total"] = int(np.bitwise_count(scorer.qual[:,0] & np.uint64(mask)).sum())
            results.append(dict(recording=row["recording"], config=config_key(config), phase=phase,
                                split=split, **stats, **totals))
    return results


def summarize(rows):
    hit = np.array([[r[f"hit{i}"] for i in range(4)] for r in rows]).sum(0)
    den = np.array([[r[f"den{i}"] for i in range(4)] for r in rows]).sum(0)
    rates = 100 * hit / den
    total = lambda key: sum(r[key] for r in rows)
    return dict(scans=len(rows), frames=total("frames"), signs=int(den[0]), agreement=float(rates[0]),
                control_adjusted=float(rates[0]-rates[1:].mean()), low=100*total("low_hits")/total("low_total"),
                mid=100*total("mid_hits")/total("mid_total"), position_m=float(np.median([r["pos_m"] for r in rows])),
                velocity_mps=float(np.median([r["vel_mps"] for r in rows])), quarters=total("quarters"),
                multiple=total("multiple"), innovations=total("innovations"), covered=total("covered"),
                logp_per_update=total("logp")/total("innovations"), rejected=total("rejected"))


def verify_control(rows):
    base = { (r["recording"], r["phase"]):r for r in sweep.local.read(sweep.ROOT / "20261206-filter-sweep/ekf/inside.csv")
             if r["config"] == CONFIG.name }
    for r in rows:
        if r["config"] == config_key(BASELINE):
            original = base[r["recording"], r["phase"]]
            assert all(r[f"hit{i}"] == int(original[f"hit{i}"]) for i in range(4))
            np.testing.assert_allclose([r["pos_m"], r["vel_mps"]],
                                      [float(original["pos_m"]), float(original["vel_mps"])], atol=1e-8, rtol=0)


if __name__ == "__main__":
    roster = sweep.local.read(sweep.WITHIN / "roster.csv")
    parts = {r["recording"]:r["split"] for r in sweep.local.read(sweep.ROOT / "20261206-filter-sweep/partition.csv")
             if "inside" in r["roles"].split(",")}
    output, summary, selected = [], {}, {}
    for split in ("development", "confirmation"):
        configs = [BASELINE] + (ALTERNATIVES if split == "development" else list(dict.fromkeys(selected.values())))
        rows = [item for row in roster if parts[row["recording"]] == split for item in process(row, configs, split)]
        verify_control(rows)
        output.extend(rows)
        summary[split] = {}
        for phase in ("inside_forward", "inside_complete"):
            phase_results = {config_key(c): summarize([r for r in rows if r["phase"] == phase and r["config"] == config_key(c)])
                             for c in configs}
            summary[split][phase] = phase_results
            if split == "development":
                selected[phase] = max(ALTERNATIVES, key=lambda c: phase_results[config_key(c)]["control_adjusted"])
            else:
                c = config_key(selected[phase])
                match = sorted((r for r in rows if r["phase"] == phase and r["config"] == c), key=lambda r:r["recording"])
                base = sorted((r for r in rows if r["phase"] == phase and r["config"] == config_key(BASELINE)), key=lambda r:r["recording"])
                assert [r["recording"] for r in match] == [r["recording"] for r in base]
                delta = np.array([a["hit0"]-b["hit0"] for a,b in zip(match,base,strict=True)])
                den = np.array([r["den0"] for r in base])
                draw = np.random.default_rng(2942).integers(len(match), size=(8000,len(match)))
                phase_results[c]["delta_95_pp"] = np.percentile(100*delta[draw].sum(1)/den[draw].sum(1), [2.5,97.5]).tolist()
        if split == "development":
            (OUT / "selection.json").write_text(json.dumps(selected, indent=2)+"\n")
    sweep.write(OUT / "per-scan.csv", output)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2)+"\n")
    print(json.dumps({"selected": selected, "confirmation":summary["confirmation"]}, indent=2))
