"""Replay each disjoint RF quarter, preserving alternatives and the archived exact winner."""
import os
import sys
import subprocess
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent
PREVIOUS = OUT.parents[1] / "20261206-filter-sweep/ekf"
sys.path.insert(0, str(PREVIOUS))
import sweep


def build(job):
    row, fold = job
    path = OUT / "banks" / (row["name"][:-4] + f"-f{fold}.npz")
    if path.exists():
        return
    obs, soft, _ = sweep.local.load(row)
    t = obs["time_s"]
    blocks = (t * 4).astype(int)
    states = np.full((4, 7, 3, 3), np.nan)
    scores = np.full((4, 7), np.nan)
    eligible = np.zeros((4, 7), dtype=bool)
    winner = np.full(4, -1)
    with np.load(sweep.WITHIN / "local" / path.name) as archive:
        expected = archive["states"]
    for q in range(4):
        train = obs["clean"] & (obs["fold"] != fold) & (blocks == q)
        if train.sum() < 18:
            assert not np.isfinite(expected[q]).any()
            continue
        dt = t[train] - (q + .5) / 4
        ms = np.rint((dt + .5) * 480_000_000).astype("i8") // 480_000
        trial = sweep.local.selector.fit(row["recording"], dt, ms, soft[train])
        states[q], scores[q], eligible[q], winner[q] = (
            trial["states"], trial["raw_scores"], trial["eligible"], trial["winner"]
        )
        if winner[q] >= 0:
            np.testing.assert_array_equal(expected[q], states[q, winner[q]])
        else:
            assert not np.isfinite(expected[q]).any()
    temp = path.with_suffix(".partial.npz")
    np.savez(temp, states=states, scores=scores, eligible=eligible, winner=winner)
    os.replace(temp, path)


if __name__ == "__main__":
    rows = sweep.local.read(sweep.WITHIN / "roster.csv")
    workers = int(sys.argv[1])
    if len(sys.argv) == 2:
        procs = [subprocess.Popen([sys.executable, __file__, str(workers), str(i)]) for i in range(workers)]
        assert [p.wait() for p in procs] == [0] * workers
    else:
        jobs = [(r, f) for r in rows for f in range(4)]
        for job in jobs[int(sys.argv[2])::workers]:
            build(job)
