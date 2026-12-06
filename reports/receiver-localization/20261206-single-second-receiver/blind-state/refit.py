"""Site-blind replay of archived RF-reader scores. No station or satellite catalog is an input."""
import argparse
import csv
import hashlib
import inspect
import sys
from pathlib import Path

import numpy as np
from scipy.special import softmax

OUT = Path(__file__).resolve().parent
ROOT = OUT
RESEARCH = OUT.parents[1]
HISTORY = RESEARCH.parents[1]
sys.path[:0] = [str(HISTORY), str(HISTORY/"src")]
from tools.rooftop_burst_replay import fullsamp06_joint as joint
from tools.rooftop_burst_replay import fullsamp06_symmetric as symmetric
from tools.rooftop_burst_replay import fullsamp06_seed as seed
from tools.rooftop_burst_replay import fullsamp07_alternate as selector
from tools.rooftop_burst_replay import velocity_prior


def adapt(func, pairs):
    """Patch audited prior expressions in memory while preserving the archived RF solver."""
    source = inspect.getsource(func)
    for before, after in pairs:
        if source.count(before) != 1:
            raise ValueError(f"Archived source changed: {before}")
        source = source.replace(before, after)
    ns = {}
    exec(compile(source, func.__code__.co_filename, "exec"), func.__globals__, ns)
    return ns[func.__name__]


def blind_setup():
    joint.orbit_prior = adapt(joint.orbit_prior,[
        ("visible = np.sum((p - SITE) * NORMAL, axis=1) > 0", "# Worldwide satellite prior"),
        ("admissible = visible & ", "admissible = "),
        ("rho_loss((h - H0) / 40_000.0) + ", ""),
    ])
    joint.axis_pool = adapt(joint.axis_pool,[
        ("max(-7_500_000.0, SITE[j] - MAX_DIST)", "-7_500_000.0"),
        ("min(7_500_000.0, SITE[j] + MAX_DIST)", "7_500_000.0"),
    ])
    symmetric.headers = adapt(symmetric.headers,[
        ("max(-7_500_000.0, joint.SITE[index] - joint.MAX_DIST)", "-7_500_000.0"),
        ("min(7_500_000.0, joint.SITE[index] + joint.MAX_DIST)", "7_500_000.0"),
    ])
    symmetric.modes = adapt(symmetric.modes,[
        ("(abs(pool[:, 0] - joint.SITE[index]) <= joint.MAX_DIST)\n        & ", ""),
    ])
    symmetric.join_modes = adapt(symmetric.join_modes,[
        ("np.linalg.norm(joint.SITE)", "6_371_008.8"),
    ])
    seed._axis_seeds = adapt(seed._axis_seeds,[
        ("abs(p - joint.SITE[index]) > joint.MAX_DIST or ", ""),
    ])
    # Do not use site-conditioned shell statistics or a historical catalog velocity histogram.
    joint.H0 = (225_000.0+850_000.0)/2
    joint.shell_heights = lambda: np.arange(226_104., 850_000., 4096.)
    velocity_prior.log_prior = lambda path, axis: (np.arange(-7875., 8000., 250.), np.zeros(64))
    # Surface any overlooked use of receiver geometry or learned marginals.
    joint.SITE = joint.NORMAL = joint.LAT = joint.LON = joint.MAX_DIST = None
    def unexpected(*args):
        raise AssertionError("Catalog or location-specific prior requested")
    velocity_prior.prior_document = unexpected


def read(path):
    with path.open() as file:
        return list(csv.DictReader(file))


def write(path, rows):
    with path.open("w") as file:
        w = csv.DictWriter(file, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def clocks(split="confirmation"):
    partition = read(RESEARCH/"20261206-filter-sweep/partition.csv")
    keys = {(r["recording"],r["clock"]) for r in partition if r["split"]==split and "inside" in r["roles"].split(",")}
    roster = read(RESEARCH/"20261206-within-second-filters/kalman/roster.csv")
    return [r for r in roster if (r["recording"],r["clock"]) in keys]


def fit_clock(r):
    for key,digest in (("native_path","native_sha"),("rf_path","rf_sha")):
        assert hashlib.sha256(Path(r[key]).read_bytes()).hexdigest() == r[digest]
    with np.load(r["native_path"]) as a,np.load(r["rf_path"]) as b:
        for key in ("slot", "fold", "counter8","time_s"):
            np.testing.assert_array_equal(a[key], b[key])
        t, folds = a["time_s"], a["fold"]
        soft = np.stack((a["soft"][:,0],b["sss_bounded"]),axis=1)
    clean = np.isfinite(soft).all(axis=(1,2,3,4))
    output,checks = [],[]
    for f in range(4):
        train = clean & (folds!=f)
        hold = clean & (folds==f)
        result = selector.fit(r["recording"], t[train]-.5, np.rint(t[train]*480_000_000).astype("i8")//480_000,soft[train])
        eligible = np.flatnonzero(result["eligible"])
        if not len(eligible):
            continue
        scores = result["raw_scores"][eligible]
        distinct = []
        for i in eligible[np.argsort(-scores)]:
            if not any(np.array_equal(result["states"][i],result["states"][j]) for j in distinct):
                distinct.append(i)
        # Each physical random fold has identical mixture mass. Tabulate a bounded,
        # training-based relative weight for distinct eligible candidates inside that fold.
        weights = softmax(16 * result["raw_scores"][distinct])
        for k,w in zip(distinct,weights,strict=True):
            state = result["states"][k]
            record = dict(recording=r["recording"],clock=r["clock"],fold=f,
                          family=selector.FAMILIES[k],winner=int(k==result["winner"]),
                          weight=float(w),score=result["raw_scores"][k])
            fields = ("x_m","y_m","z_m","vx_mps","vy_mps","vz_mps","ax_mps2","ay_mps2","az_mps2")
            record.update(zip(fields,state.ravel(),strict=True))
            output.append(record)
        p,v,a = result["states"][result["winner"]]
        dt = t[hold,None]-.5
        xyz = p + v*dt + .5*a*dt**2
        words = xyz.copy().view("<u8")
        signs = ((words[...,None] >> np.arange(64,dtype="u8")) & 1).astype(bool)
        y = soft[hold,0]<0
        q = (y==(soft[hold,1]<0))&(abs(soft[hold,0])>=.55)&(abs(soft[hold,1])>=.55)
        hits = (q & (y==signs[:,None])).sum((0,2,3))
        total=q.sum((0,2,3))
        checks.append(dict(recording=r["recording"],clock=r["clock"],fold=f,frames=int(hold.sum()),
                           **{f"hits{i}":h for i,h in enumerate(hits)},**{f"total{i}":d for i,d in enumerate(total)}))
    if output:
        total=sum(r["weight"] for r in output)
        for item in output:
            item["weight"]/=total
        write(OUT/(r["recording"]+"-candidates.csv"),output)
        write(OUT/(r["recording"]+"-held.csv"),checks)
        print(r["recording"],len(output),flush=True)
    else:
        raise RuntimeError("No eligible trajectories for "+r["recording"])


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("worker",type=int,nargs="?")
    parser.add_argument("--workers",type=int,default=4)
    parser.add_argument("--development",action="store_true")
    args=parser.parse_args()
    split="development" if args.development else "confirmation"
    if args.development:
        OUT=ROOT/"development"
        OUT.mkdir(exist_ok=True)
    if args.worker is None:
        for suffix in ("candidates","held"):
            rows=[row for r in clocks(split) for row in read(OUT/(r["recording"]+"-"+suffix+".csv"))]
            write(OUT/(suffix+".csv"),rows)
    else:
        blind_setup()
        for row in clocks(split)[args.worker::args.workers]: fit_clock(row)
