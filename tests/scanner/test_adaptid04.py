from types import SimpleNamespace

import numpy as np
import pytest

from leo.scanner import adaptid04 as ids


def reading(visit, *, rx=0, ch=1, word=4716, measured=5, age_s=None):
    return dict(
        visit=visit,
        rx=rx,
        ch=ch,
        counter=round((visit if age_s is None else age_s) * ids.RATE),
        measured=measured,
        word=word,
        wrong=100 + visit,
        ctrl_minus2=200 + visit,
        ctrl_plus2=300 + visit,
        ctrl_time=400 + visit,
        wrong_minus2=500 + visit,
        wrong_plus2=600 + visit,
        wrong_time=700 + visit,
    )


def test_repeat_requires_distinct_physical_exposures_time_and_symmetrical_controls():
    a = reading(1)
    another_lane = reading(1, rx=1)
    assert not ids.matches([a, another_lane], "word")
    for b in [
        reading(2, ch=2),
        reading(2, age_s=31.0001),
        reading(2, measured=3),
        reading(2) | {"ctrl_time": a["word"]},
        reading(2) | {"ctrl_plus2": a["ctrl_plus2"]},
        reading(2) | {"ctrl_time": None},
    ]:
        assert not ids.matches([a, b], "word")
    b = reading(2, age_s=31)
    assert ids.matches([a, another_lane, b], "word") == [(a, b)]


def test_holdout_requires_two_discovery_visits_and_an_independent_third_with_controls():
    a, b, h = [reading(i) for i in (1, 2, 3)]
    rejected = reading(4) | {"ctrl_time": a["ctrl_time"]}
    distant = reading(80)
    words, _ = ids.candidate_summary([a, b, h, rejected, distant], "word", {1, 2})
    assert words[0]["heldout_visit_numbers"] == [3]
    assert words[0]["discovery_visits"] == 2
    words, _ = ids.candidate_summary([a, b, h], "word", {1})
    assert words[0]["heldout_visits"] == 0
    words, _ = ids.candidate_summary([a, b, h | {"ch": 2}], "word", {1, 2})
    assert words[0]["heldout_visits"] == 0


def test_wrong_symbol_must_compete_against_the_same_discovery_and_heldout_visits():
    rows = [reading(v, word=1000 + v) | {"wrong": 555} for v in (1, 2, 3)]
    correct, _ = ids.candidate_summary(rows, "word", {1, 2})
    wrong, _ = ids.candidate_summary(rows, "wrong", {1, 2})
    assert correct == []
    assert wrong[0]["word"] == 555 and wrong[0]["heldout_visit_numbers"] == [3]


def test_split_is_stable_per_channel_across_lane_order_and_loss_of_signal():
    rows = [
        reading(100 * ch + v, ch=ch, rx=rx) for ch in (1, 2) for v in range(20) for rx in (0, 1)
    ]
    expected = ids.discovery_visits(rows)
    assert ids.discovery_visits([r | {"measured": 0} for r in rows[::-1]]) == expected
    assert [sum(v // 100 == ch for v in expected) for ch in (1, 2)] == [12, 12]


def test_sparse_track_interpolates_internal_epochs_and_rejects_distant_cfo():
    start = 1000
    t = start + 3 * ids.PERIOD
    seeds = [[start, 0, 0.8], [t, 0, 0.9], [t + 4, 200000, 1.0], [199999, 0, 1.0]]
    times, offsets, seen = ids.sparse_track(seeds)
    np.testing.assert_array_equal(seen, [True, False, False, True])
    np.testing.assert_allclose(offsets, 0)
    np.testing.assert_allclose(times, start + np.arange(4) * ids.PERIOD)


def test_scoring_requests_negative_controls_only_for_measured_preambles(monkeypatch):
    times = np.array([400.0, 14000.0, 27000.0, 41000.0])
    seen = np.ones(4, dtype=bool)
    extraction = []

    def extract(iq, t, f, sss):
        extraction.append(t.copy())
        return np.ones((len(t), 1)), np.full((len(t), 1), 2), np.ones(len(t))

    pool = SimpleNamespace(extract=extract, timing_track=lambda *args: (times, times * 0, seen, {}))
    reader = SimpleNamespace(acquire=lambda *args: list(range(8)), pool=pool)
    monkeypatch.setattr(ids, "load_reader", lambda: (reader, []))
    monkeypatch.setattr(ids, "force_word", lambda pool, data, shift=0: int(data[0, 0]) + shift)
    raw = np.zeros((ids.LENGTH, 2), dtype="<i2")
    out = ids.score(raw)
    assert out["measured"] == 4 and out["mode"] == "native_track"
    assert tuple(out[k] for k in ids.CONTROLS["word"]) == (2, -1, 3, 1)
    np.testing.assert_array_equal(extraction[1], extraction[0] + 3200)
    with pytest.raises(ValueError, match="CI16"):
        ids.score(raw.astype(float))
