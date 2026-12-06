"""Transport site-blind rooftop RF branch alternatives into simulated ECEF states."""
import csv
import json
import sys
from pathlib import Path

import numpy as np


OUT = Path(__file__).resolve().parent
ROOT = OUT.parent
PRIOR = ROOT.parent / "20261206-single-second-receiver"
sys.path.insert(0, str(PRIOR / "global256"))
import make_orbits as orbit

SEED = 26126053
OMEGA = np.array([0., 0., orbit.EARTH_ROTATION_RATE_RAD_S])
STATE_FIELDS = ("x_m", "y_m", "z_m", "vx_mps", "vy_mps", "vz_mps")


def table(path):
    with path.open() as file:
        return list(csv.DictReader(file))


def source_banks():
    rows = table(PRIOR / "blind-state/development/candidates.csv")
    donors = table(PRIOR / "global256/development-state-errors-rtn.csv")
    data = []
    for donor in donors:
        record = donor["recording"]
        groups = []
        for fold in range(4):
            bank = [r for r in rows if r["recording"] == record
                    and r["clock"] == donor["clock"] and int(r["fold"]) == fold]
            states = np.array([[float(row[k]) for k in STATE_FIELDS] for row in bank])
            weight = np.array([float(row["weight"]) for row in bank])
            np.testing.assert_allclose(weight.sum(), .25)
            winners = [i for i, r in enumerate(bank) if int(r["winner"])]
            assert winners == [int(np.argmax(weight))]
            groups.append((states, weight / weight.sum(), winners[0], [r["family"] for r in bank]))
        data.append(groups)
    return [r["recording"] for r in donors], data


def transported(states, hidden, p, v, a):
    """Preserve orbital orientation, including Earth-rotation terms for giant aliases."""
    anchor_p, anchor_v = np.split(states[hidden], 2)
    rot = orbit.rtn(p, v) @ orbit.rtn(anchor_p, anchor_v).T
    delta_p = states[:, :3] - anchor_p
    delta_vi = states[:, 3:] - anchor_v + np.cross(OMEGA, delta_p)
    dx = delta_p @ rot.T
    dv = delta_vi @ rot.T - np.cross(OMEGA, dx)
    qp, qv = p + dx, v + dv
    qa = np.stack([orbit.grav(x, u) for x, u in zip(qp, qv, strict=True)])
    np.testing.assert_array_equal(qp[hidden], p)
    np.testing.assert_array_equal(qv[hidden], v)
    np.testing.assert_array_equal(qa[hidden], a)
    return qp, qv, qa


def scalar_quantiles(values):
    return dict(zip(("median", "p90", "p95", "p99", "maximum"),
                    map(float, np.quantile(values, [.5,.9,.95,.99,1.])), strict=True))


def main():
    recordings, banks = source_banks()
    max_candidates = max(len(g[1]) for group in banks for g in group)
    with np.load(ROOT / "sky/sequences.npz") as f:
        sky = {k:f[k] for k in ("measured_p","measured_v","measured_a","development_row",
                                "true_p","true_v","true_site_ecef_m","true_site_lat_deg","true_site_lon_deg")}
    shape = sky["development_row"].shape
    top = {k: np.empty((*shape, 3)) for k in ("measured_p", "measured_v", "measured_a")}
    all_branch = {k: np.full((*shape,max_candidates,3), np.nan) for k in top}
    all_branch["weight"] = np.zeros((*shape, max_candidates))
    all_branch["family"] = np.full((*shape, max_candidates), "", dtype="U12")
    winner = np.empty(shape, int)
    oracle = np.empty(shape, int)
    count = np.empty(shape, np.int16)
    top_weight = np.empty(shape)
    rng_fold, rng_branch = [np.random.default_rng(s) for s in np.random.SeedSequence(SEED).spawn(2)]
    folds = rng_fold.integers(4, size=shape)
    for i,k in np.ndindex(shape):
        states, w, chosen, families = banks[sky["development_row"][i,k]][folds[i,k]]
        hidden = rng_branch.choice(len(w), p=w)
        winner[i,k], oracle[i,k], count[i,k], top_weight[i,k] = chosen, hidden, len(w), w[chosen]
        transported_states = transported(states, hidden, *(sky[key][i,k] for key in top))
        for key, variants in zip(top, transported_states, strict=True):
            all_branch[key][i,k,:len(w)] = variants
            top[key][i,k] = variants[chosen]
        all_branch["weight"][i,k,:len(w)] = w
        all_branch["family"][i,k,:len(w)] = families
    np.testing.assert_allclose(all_branch["weight"].sum(axis=-1), 1.)
    correct = winner == oracle
    for key in top:
        np.testing.assert_array_equal(top[key][correct], sky[key][correct])
    extra = dict(development_recording=np.asarray(recordings)[sky["development_row"]],
                 fold=folds, winner=winner, candidate_count=count, top_weight=top_weight)
    np.savez_compressed(OUT/"top-states.npz", **top, **extra)
    np.savez_compressed(OUT/"branch-states.npz", **all_branch, **extra)
    np.savez_compressed(OUT/"simulation-audit.npz", hidden_branch=oracle)
    separation = np.linalg.norm(top["measured_p"] - sky["measured_p"],axis=-1)
    v_separation = np.linalg.norm(top["measured_v"] - sky["measured_v"],axis=-1)
    site = sky["true_site_ecef_m"][:,None,:]
    phi,lam = np.deg2rad([sky["true_site_lat_deg"],sky["true_site_lon_deg"]])
    normal = np.stack((np.cos(phi)*np.cos(lam),np.cos(phi)*np.sin(lam),np.sin(phi)),axis=-1)
    below = ((top["measured_p"]-site) * normal[:,None,:]).sum(-1)<0
    primary_below = ((sky["measured_p"]-site) * normal[:,None,:]).sum(-1)<0
    n = int(np.prod(shape))
    summary = dict(seed=SEED, sites=shape[0], observations=n,
        development_recordings=len(banks), random_fold_count=4, max_candidates=max_candidates,
        actual_winner_matches=int(correct.sum()), expected_winner_matches=float(top_weight.sum()),
        branch_displacement_m=scalar_quantiles(separation), branch_velocity_shift_mps=scalar_quantiles(v_separation),
        position_shift_over_100m=int((separation>100).sum()), position_shift_over_1km=int((separation>1e3).sum()),
        position_shift_over_10km=int((separation>1e4).sum()), position_shift_over_100km=int((separation>1e5).sum()),
        top_state_position_error_m=scalar_quantiles(np.linalg.norm(top["measured_p"]-sky["true_p"],axis=-1)),
        top_state_velocity_error_mps=scalar_quantiles(np.linalg.norm(top["measured_v"]-sky["true_v"],axis=-1)),
        velocity_shift_over_100mps=int((v_separation>100).sum()), top_below_true_horizon=int(below.sum()),
        conditional_below_true_horizon=int(primary_below.sum()),
        prefix={nobs:dict(any_shift_above_100km=int(np.any(separation[:,:nobs]>1e5,axis=1).sum()),
                    any_top_below_true_horizon=int(np.any(below[:,:nobs],axis=1).sum())) for nobs in (1,2,4,8,16)})
    (OUT/"branch-summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    main()
