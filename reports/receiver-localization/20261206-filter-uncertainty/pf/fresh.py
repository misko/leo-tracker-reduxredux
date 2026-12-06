"""New 750 ms RF proposal for the previous matched particle experiment."""
from pathlib import Path
import sys

import numpy as np

OUT = Path(__file__).resolve().parent
OLD = OUT.parents[1] / "20261206-filter-sweep/inside-pf"
sys.path.insert(0, str(OLD))
import sweep
from sweep import local, baseline


def quarter3(r, f, t, training, soft):
    k = np.flatnonzero(training & (t < .75))
    path = OUT / "fits" / (r["name"][:-4] + f"-f{f}.npz")
    if len(k) <= 192:
        return None
    if not path.exists():
        q = local.selector.fit(r["recording"], t[k]-.5,
            np.rint(t[k]*480e6).astype("i8") // 480000, soft[k])
        np.savez(path, **{key:q[key] for key in ("eligible","raw_scores","states","winner")}, rows=k)
    with np.load(path) as z:
        np.testing.assert_array_equal(z["rows"], k)
        if int(z["winner"]) < 0:
            return None
        return {key:z[key] for key in z.files}


def rows():
    return local.read(baseline.PREV/"kalman/roster.csv")


if __name__ == "__main__":
    for r in rows()[int(sys.argv[1])::int(sys.argv[2])]:
        z, soft, _ = local.load(r)
        for f in range(4):
            quarter3(r, f, z["time_s"], z["clean"] & (z["fold"] != f), soft)
        print(r["recording"], flush=True)
