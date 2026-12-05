import json

import numpy as np
import pytest

from tools.rooftop_burst_replay import fullsamp07 as draft
from tools.rooftop_burst_replay import fullsamp07_alternate as alternate
from tools.rooftop_burst_replay import fullsamp07_pairs as pairs
from tools.rooftop_burst_replay import fullsamp07_production as prod


def roster(n):
    name = "production-random-receiver-frames"
    slots = np.arange(n)
    ticks = slots * 640_000
    return (
        name,
        1,
        slots,
        ticks + 320,
        ticks / 480_000_000,
        draft.windows.receiver_folds(name, ticks),
    )


def test_from_training_refills_reproduces_polished_cached_pair_and_final_winner():
    joint, symmetric = pairs.joint, pairs.symmetric
    rng = np.random.default_rng(93)
    ticks = np.sort(rng.choice(750, 54, replace=False)) * 640_000
    t = ticks / 480_000_000 - 0.5
    p = joint.SITE + joint.H0 * joint.NORMAL
    v = symmetric.circular_projection(p[None], np.array([[4000.0, -5000.0, 2400.0]]))[0]
    a = joint.acceleration(p, v)
    xyz = np.ascontiguousarray(p + t[:, None] * v + 0.5 * t[:, None] ** 2 * a)
    bits = (xyz.view("u8")[..., None] >> draft.BITS) & 1
    target = 1 - 2 * bits.astype("f4")
    soft = rng.uniform(-1, 1, (len(t), 2, 4, 3, 64)).astype("f4")
    soft[:, :, 0] = target[:, None]
    candidates = pairs.fit(t, target, draft.OFFSETS, draft.STEPS_M)[0]
    assert np.isfinite(candidates).all()
    prefix = symmetric.fit(t, target, draft.OFFSETS, draft.STEPS_M)
    archived = alternate.fit("trial", t, ticks // 480_000, soft, candidates, prefix)
    fresh = alternate.fit("trial", t, ticks // 480_000, soft)
    for key in (
        "winner",
        "eligible",
        "reason",
        "inner_delta",
        "outer_delta",
        "anchor_index",
        "inner_anchor_index",
    ):
        np.testing.assert_array_equal(fresh[key], archived[key])
    active = [0, 1, 2, 4, 5, 6]
    np.testing.assert_array_equal(fresh["states"][active], archived["states"][active])
    np.testing.assert_array_equal(fresh["raw_scores"][active], archived["raw_scores"][active])
    assert np.isnan(fresh["states"][3]).all() and fresh["winner"] >= 0


def test_from_training_refills_materializes_symmetric_prefix_when_all_pairs_abstain(monkeypatch):
    ticks = np.arange(8) * 640_000
    t = ticks / 480_000_000 - 0.5
    soft = np.zeros((len(t), 2, 4, 3, 64), dtype="f4")
    prefix = np.arange(9, dtype=float).reshape(3, 3) + 1
    fitted = []

    def symmetric_fit(time, target, offsets, steps):
        np.testing.assert_array_equal(time, t)
        np.testing.assert_array_equal(target, soft[:, 0, 0])
        fitted.append(True)
        return prefix

    monkeypatch.setattr(alternate.symmetric, "fit", symmetric_fit)
    monkeypatch.setattr(alternate, "_scores", lambda states, axes: states[:, 0, 0])
    result = alternate.fit("sparse", t, ticks // 480_000, soft)
    assert fitted == [True] and result["winner"] == 3
    np.testing.assert_array_equal(result["states"][3], prefix)
    np.testing.assert_array_equal(result["anchor_index"], [3, 3, 3])


def test_clock_excludes_held_and_unclean_frames_and_reports_each_selected_source(monkeypatch):
    args = roster(100)
    fold, time = args[-1], args[-2]
    readers = np.ones((len(time), 2, 4, 3, 64), dtype="f4")
    readers[9, 1, 2, 0, 8] = np.nan
    rows = []
    winners = (1, 3, 6, -1)

    def select(recording, train_time, millis, data):
        k = len(rows)
        mask = (fold != k) & (args[2] != 9)
        np.testing.assert_array_equal(train_time, time[mask] - 0.5)
        np.testing.assert_array_equal(data, readers[mask])
        rows.append(k)
        return dict(
            winner=winners[k],
            states=np.ones((7, 3, 3)),
            eligible=np.ones(7, bool),
            raw_scores=np.zeros(7),
            inner_delta=np.zeros((3, 2)),
            outer_delta=np.zeros((3, 2)),
            anchor_index=[1, 1, 1],
            inner_anchor_index=[3, 3, 3],
            reason=["alternate"] * 3,
        )

    monkeypatch.setattr(alternate, "fit", select)
    result = prod.analyze_clock(*args, readers[:, 0], readers[:, 1])
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result["schema"] == prod.SCHEMA
    assert [r["source"] for r in result["per_fold"]] == ["XZ", "prefix", "alt_YZ", "unavailable"]
    assert result["held_rows"] == np.flatnonzero((fold != 3) & (args[2] != 9)).tolist()
    assert sum(result["source_frames"].values()) == len(fold)
    assert result["source_frames"]["prefix"] == np.sum((fold == 1) & (args[2] != 9))
    assert result["source_frames"]["unavailable"] == len(fold) - result["predicted_frames"]
    assert np.asarray(result["qualified_counts"]).shape == (4, 3, 64)
    assert np.all(np.asarray(result["qualified_counts"]) == result["predicted_frames"])


def test_sparse_or_malformed_clock():
    args = roster(0)
    empty = np.zeros((0, 4, 3, 64), dtype="f4")
    result = prod.analyze_clock(*args, empty, empty)
    assert result["source_frames"] == dict.fromkeys(prod.SOURCES, 0)
    assert [r["status"] for r in result["per_fold"]] == ["insufficient_clean_frames"] * 4
    with pytest.raises(ValueError, match="four placements"):
        prod.analyze_clock(*args, empty, empty[:, 0])
