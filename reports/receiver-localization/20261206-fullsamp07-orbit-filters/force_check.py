"""Hold each released random-fold midpoint state fixed and change only its short-arc physics."""
import csv
import json
from pathlib import Path
import sys

import numpy as np
from sgp4.earth_gravity import wgs84

OUT = Path(__file__).resolve().parent
ARCHIVE = OUT.parent / "20261205-fullsamp07-alternate"
CAUSAL = OUT.parent / "20261205-fullsamp07-causal"
sys.path[:0] = [str(ARCHIVE / "source"), str(ARCHIVE / "source/src")]
from tools.rooftop_burst_replay.fullsamp06_joint import MU, acceleration


def force(p, v, with_j2):
    a = acceleration(p, v)
    if with_j2:
        radius = np.linalg.norm(p, axis=1, keepdims=True)
        zterm = 5 * np.square(p[:, 2:3] / radius)
        a += (1.5 * wgs84.j2 * MU * (1000 * wgs84.radiusearthkm)**2 / radius**5
              * p * (zterm - [1, 1, 3]))
    return a


def integrate(p, v, dt, with_j2):
    a1 = force(p, v, with_j2)
    v2 = v + .5*dt*a1
    a2 = force(p + .5*dt*v, v2, with_j2)
    v3 = v + .5*dt*a2
    a3 = force(p + .5*dt*v2, v3, with_j2)
    v4 = v + dt*a3
    a4 = force(p + dt*v3, v4, with_j2)
    return p + dt/6*(v+2*v2+2*v3+v4), v + dt/6*(a1+2*a2+2*a3+a4)


def evaluate(r, pooled, shifts):
    with (np.load(ARCHIVE / "clocks" / r["name"]) as z, np.load(r["native_path"]) as primary,
          np.load(r["rf_path"]) as secondary):
        for source in (primary, secondary):
            for field in ("time_s", "slot", "fold", "counter8"):
                np.testing.assert_array_equal(z[field], source[field])
        state = z["states"][z["arms"].tolist().index("protected")]
        used = z["clean"] & np.isfinite(state).all((1, 2))[z["fold"]]
        assert used.any()
        p, v, a = np.moveaxis(state[z["fold"][used]], 1, 0)
        dt = (z["time_s"][used] - .5)[:, None]
        baseline = p + dt*v + .5*dt*dt*a, v + dt*a
        one, two = primary["soft"][used, 0], secondary["sss_bounded"][used]
        agree = (np.signbit(one) == np.signbit(two)) & (abs(one) >= .55) & (abs(two) >= .55)
        row = dict(recording=r["recording"], clock=r["clock"], frames=int(used.sum()))
        for i, label in enumerate(("production", "rk4", "rk4_j2")):
            xyz, vel = baseline if i == 0 else integrate(p, v, dt, i == 2)
            if i:
                for name, x, y in (("position_m", xyz, baseline[0]), ("velocity_mps", vel, baseline[1])):
                    row[f"{label}_{name}_p95"] = float(np.quantile(np.linalg.norm(x-y, axis=1), .95))
            bits = ((xyz.view("<u8")[:, :, None] >> shifts) & 1).astype(bool)
            hits = agree & (bits[:, None] == np.signbit(one))
            for j, band in enumerate((slice(0,16), slice(16,43), slice(43,64))):
                pooled[i, j, 0] += hits[..., band].sum((0, 2, 3))
                pooled[i, j, 1] += agree[..., band].sum((0, 2, 3))
        return row


def main():
    links = [json.loads(line) for line in (CAUSAL/"links/associations.jsonl").read_text().splitlines()]
    keys = {(r["recording"], str(r["clock"])) for r in links if r["cohort"] == "prior"}
    with (ARCHIVE/"roster.csv").open() as stream:
        roster = [r for r in csv.DictReader(stream) if (r["recording"],r["clock"]) in keys]
    assert len(roster) == len(keys)
    pooled = np.zeros((3,3,2,4), dtype=np.int64)
    shifts = np.arange(64, dtype=np.uint64)
    rows = [evaluate(r, pooled, shifts) for r in roster]
    np.testing.assert_array_equal(pooled[0, :, 1], pooled[2, :, 1])
    with (OUT/"force-per-clock.csv").open("w") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0]); writer.writeheader(); writer.writerows(rows)
    fractions = np.round(100 * pooled[:, :, 0] / pooled[:, :, 1], 5)
    result = dict(clocks=len(rows), recordings=len(set(r["recording"] for r in rows)),
                  frames=sum(r["frames"] for r in rows), models=["production","rk4","rk4_j2"],
                  bands=["0-15","16-42","43-63"], placements=["target","following_symbol","342us","620us"],
                  agreement_percent=fractions.tolist(), hits=pooled[:,:,0].tolist(), qualified=pooled[0,:,1].tolist(),
                  median_of_per_clock_p95={k:float(np.median([r[k] for r in rows])) for k in rows[0] if k.endswith("_p95")})
    (OUT/"force-check.json").write_text(json.dumps(result,indent=2)+"\n")
    print(rows.__len__(), result["frames"],fractions[:,:,0],result["median_of_per_clock_p95"])


if __name__ == "__main__":
    main()
