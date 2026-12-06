"""Compare a constant and blockwise coordinate-time residual inside a single clip."""
import csv
import json
from pathlib import Path
import sys
import numpy as np

OUT = Path(__file__).resolve().parent
RESEARCH = OUT.parents[1]
ARCHIVE = RESEARCH / "20261205-fullsamp07-alternate"
CAUSAL = RESEARCH / "20261205-fullsamp07-causal"
sys.path.insert(0, str(CAUSAL/"bits"))
import analyze as archive_stats

GRID = np.array(sorted([0] + [sgn*4**n for n in range(9) for sgn in (-1, 1)]))
ZERO = GRID.tolist().index(0)
BITS = np.arange(64, dtype=np.uint64)
BANDS = (slice(0, 64), slice(16, 43), slice(0, 16))
GROUPS = ("all", "middle", "low")
MODELS = ("released", "constant", "blockwise")
PRIOR = np.full(len(GRID), .5/(len(GRID)-1))
PRIOR[ZERO] = .5
TRANS = np.zeros((len(GRID), len(GRID)))
for k in range(len(GRID)):
    TRANS[k,k] = .9
    TRANS[k,max(k-1,0)] += .05
    TRANS[k,min(k+1,len(GRID)-1)] += .05
with np.errstate(divide="ignore"):
    LOG_TRANS = np.log(TRANS)


def forecast(state, times, ticks):
    p, v, a = state
    dt = times[...,None] - .5 + np.asarray(ticks)[...,None]/480_000_000
    return p + dt*v + (.5*dt*dt)*a


def fit(state, t, obs, qual, blocks):
    dt_grid = t[:,None]
    words = forecast(state, dt_grid, GRID[None,:]).view("<u8")
    bits = ((words[...,None] >> BITS[16:43]) & 1).astype(bool)
    use = (bits != bits[:,ZERO:ZERO+1]).any(1) & qual[:,:,16:43]
    mass = use.sum(axis=(1,2))
    scores = np.count_nonzero((bits == obs[:,None,:,16:43]) & use[:,None], axis=(2,3))
    scores = (2*scores - mass[:,None]) / np.maximum(mass[:,None], 1)
    emission = np.zeros((20, len(GRID)))
    np.add.at(emission, blocks, scores)
    fixed = np.argmax(np.log(PRIOR) + emission.sum(0))
    dp = np.log(PRIOR) + emission[0]
    back = []
    for row in emission[1:]:
        options = dp[:,None] + LOG_TRANS
        back.append(options.argmax(0))
        dp = row + options.max(0)
    path = [dp.argmax()]
    for previous in reversed(back):
        path.append(previous[path[-1]])
    return fixed, np.array(path[::-1])


def grade(name, r):
    with np.load(ARCHIVE/"clocks"/r["name"]) as z, np.load(r["native_path"]) as a, np.load(r["rf_path"]) as b:
        for key in ("slot", "counter8", "time_s", "fold"):
            np.testing.assert_array_equal(a[key], z[key])
            np.testing.assert_array_equal(b[key], z[key])
        t, fold, clean = z["time_s"], z["fold"], z["clean"]
        states = z["states"][z["arms"].tolist().index("protected")]
        left, right = a["soft"][:,0], b["sss_bounded"]
        observed = left < 0
        qualified = (observed == (right < 0)) & (abs(left)>=.55) & (abs(right)>=.55)
        block = np.floor(t*20).astype(int)
        assert np.all((0 <= block) & (block < 20))
        hits = np.zeros((3, len(BANDS),4), dtype=int)
        total = np.zeros((len(BANDS),4), dtype=int)
        changed = np.zeros(3, dtype=int)
        transitions = 0
        held_frames = 0
        for k,state in enumerate(states):
            if not np.isfinite(state).all():
                continue
            tr, h = clean & (fold != k), clean & (fold == k)
            fixed, path = fit(state, t[tr], observed[tr,0], qualified[tr,0], block[tr])
            transitions += sum(path[1:] != path[:-1])
            held_frames += int(h.sum())
            for j,shift in enumerate((np.zeros(h.sum(), dtype=int), np.full(h.sum(),GRID[fixed]), GRID[path[block[h]]])):
                bits = ((forecast(state,t[h],shift).view("<u8")[...,None] >> BITS) & 1).astype(bool)
                matched = qualified[h] & (bits[:,None] == observed[h])
                for s,band in enumerate(BANDS):
                    hits[j,s] += matched[...,band].sum((0,2,3))
                    if j == 0:
                        total[s] += qualified[h,...,band].sum((0,2,3))
                changed[j] += np.count_nonzero(shift)
    assert held_frames
    meta = dict(recording=name["recording"],clock=name["clock"],cycle=r["cycle"],norad=name["norad"],
                frames=held_frames,constant_nonzero=int(changed[1]),blockwise_nonzero=int(changed[2]),
                transitions=int(transitions))
    return meta, hits, total


def main():
    roster = {(r["recording"],int(r["clock"])):r for r in archive_stats.readcsv(ARCHIVE/"roster.csv")}
    refs = [json.loads(line) for line in (CAUSAL/"links/associations.jsonl").read_text().splitlines()]
    refs = [r for r in refs if r["cohort"]=="prior"]
    outputs = [grade(row, roster[row["recording"],row["clock"]]) for row in refs]
    rows = [v[0] for v in outputs]
    counts = np.stack([v[1] for v in outputs])
    totals = np.stack([v[2] for v in outputs])
    groups = archive_stats.group_indices(rows)
    clusters = np.stack([counts[ix].sum(0) for ix in groups])
    denom = np.stack([totals[ix].sum(0) for ix in groups])
    rng = np.random.default_rng(6007)
    mult = rng.multinomial(len(groups), np.full(len(groups),1/len(groups)), size=3000)
    boot = 100*np.einsum("tg,gmsp->tmsp",mult,clusters)/np.einsum("tg,gsp->tsp",mult,denom)[:,None]
    effect = boot - boot[:,0:1]
    relative = effect[:,:,:,0] - effect[:,:,:,1:].mean(3)
    rates = 100 * counts.sum(0)/totals.sum(0)
    out = {"clocks":len(rows),"scans":len({r["recording"] for r in rows}),"frames":sum(r["frames"] for r in rows),
           "spacecraft_cycle_clusters":len(groups),"constant_nonzero_frames":sum(r["constant_nonzero"] for r in rows),
           "blockwise_nonzero_frames":sum(r["blockwise_nonzero"] for r in rows),
           "block_transitions":sum(r["transitions"] for r in rows), "models": {}}
    for m,model in enumerate(MODELS):
        out["models"][model] = {}
        for s,band in enumerate(GROUPS):
            delta = rates[m,s]-rates[0,s]
            out["models"][model][band] = dict(agreement_pct=rates[m,s].tolist(), delta_pp=delta.tolist(),
                target_minus_control_change_pp=float(delta[0]-delta[1:].mean()),
                target_minus_control_95pct=np.quantile(relative[:,m,s],[.025,.975]).tolist())
    with (OUT/"per-clock.csv").open("w") as stream:
        writer=csv.DictWriter(stream,fieldnames=rows[0]); writer.writeheader(); writer.writerows(rows)
    np.savez_compressed(OUT/"sign-counts.npz", counts=counts, denominators=totals)
    (OUT/"summary.json").write_text(json.dumps(out,indent=2)+"\n")
    print(json.dumps({k:v for k,v in out.items() if k!="models"}), flush=True)
    print(rates[:,:,0], flush=True)


if __name__=="__main__":
    main()
