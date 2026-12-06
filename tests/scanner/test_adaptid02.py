import json
from types import SimpleNamespace

import numpy as np
import pytest

from leo.scanner import adaptid02
from leo.scanner import adaptive_id_evidence as receiver
from leo.scanner.adaptid01 import BITS, observed, random_frame_folds
from tests.scanner.test_adaptid01 import setup_carriers


def evaluate(pool, data, *, wrong=None, measured=None, quality=None, detailed=True):
    n = len(data)
    zero = np.zeros_like(data)
    return adaptid02.evaluate(
        pool,
        (data, zero if wrong is None else wrong, zero, zero),
        np.arange(n) * 13_333,
        np.zeros(n),
        np.ones(n, bool) if measured is None else measured,
        np.full(n, 0.8) if quality is None else quality,
        receiver.SPLIT_SEED,
        include_phase=detailed,
    )


def test_known_word_scored_once_per_frame_with_matched_reproducible_folds():
    pool, data = setup_carriers()
    # 37 slots exercises the uneven split as well as both ends of the recording.
    data = data[:37]
    original = evaluate(pool, data, detailed=False)
    detailed = evaluate(pool, data)
    diag = detailed.pop("adaptid02")
    assert original == detailed
    assert original["number_low15"] == diag["coherent_candidate_low15"] == 1197
    gate = original["frame_holdout"]
    assert gate["scheme"] == "random_frame_4fold"
    fold = np.array(gate["fold_by_slot"])
    assert gate["fold_sizes"] == [10, 9, 9, 9]
    assert [f["fold"] for f in diag["frames"]] == fold.tolist()
    assert len(gate["controls"]) == 7 and not original["qualified_controls"]
    for placement in (gate["primary"], *gate["controls"].values()):
        for method in placement["weightings"].values():
            assert [f["held_slots"] for f in method["folds"]] == gate["fold_sizes"]
            assert all(f["training_slots"] + f["held_slots"] == len(data) for f in method["folds"])
    for method in gate["primary"]["weightings"].values():
        assert {f["train_word_low15"] for f in method["folds"]} == {1197}
        assert (method["supported_bits"], method["supported_markers"]) == (15, 4)
        for key in ("id_projection", "marker_projection"):
            np.testing.assert_allclose(
                method[key], np.sum([f[key] for f in method["folds"]], axis=0)
            )
    for k in range(4):
        ix = np.flatnonzero(fold == k)
        assert np.ptp(ix) > len(data) // 2 and np.any(np.diff(ix) > 1)
    json.dumps(original, allow_nan=False)
    json.dumps(diag, allow_nan=False)


def test_held_target_corruption_preserves_training_and_reverses_its_projection():
    pool, data = setup_carriers()
    _, fold = random_frame_folds(len(data), receiver.SPLIT_SEED)
    weights = {"equal": np.ones(len(data))}
    obs = observed(pool, data)

    def score(tones):
        return adaptid02.placement_gate(pool, tones, fold, weights)["weightings"]["equal"]["folds"][
            2
        ]

    initial = score(obs)
    obs[fold == 2, 11 + 4] *= -1
    altered = score(obs)
    assert initial["train_word_low15"] == altered["train_word_low15"] == 1197
    assert altered["id_projection"][4] == pytest.approx(-initial["id_projection"][4])
    obs[:, pool.HELD] *= -1
    reversed_markers = score(obs)
    assert reversed_markers["train_word_low15"] == 1197
    np.testing.assert_allclose(reversed_markers["id_projection"], altered["id_projection"])
    np.testing.assert_allclose(
        reversed_markers["marker_projection"], -np.array(altered["marker_projection"])
    )


def test_missing_target_cannot_self_reference_and_tied_control_cannot_veto():
    anchors = np.zeros(8, complex)
    ids = np.zeros((8, 15), complex)
    ids[:, 2] = 1e9
    signals, _ = adaptid02.held_projections(anchors, ids, np.ones((8, 4), complex), word=0)
    assert (signals[:, 2] == 0).all()
    pool, data = setup_carriers()
    changed = data.copy()
    changed[:, 15 + 2] = 0
    assert evaluate(pool, changed, detailed=False)["number_low15"] is None
    clean = evaluate(pool, data, detailed=False)
    assert clean["qualified_controls"] == []
    wrong = evaluate(pool, data, wrong=data)
    assert wrong["number_low15"] is None and "wrong_slot" in wrong["qualified_controls"]
    assert wrong["frame_holdout"]["controls"]["wrong_slot"] == clean["frame_holdout"]["primary"]
    assert wrong["adaptid02"]["coherent_candidate_low15"] is None


def test_empty_validation_weight_and_reserved_marker_failure_abstain():
    pool, data = setup_carriers()
    _, fold = random_frame_folds(len(data), receiver.SPLIT_SEED)
    q = np.where(fold == 1, 0.1, 0.8)
    missing = evaluate(pool, data, quality=q, detailed=False)
    assert missing["number_low15"] is None
    assert any("zero weight" in s for s in missing["reasons"])
    data[:, 4 + pool.HELD[0]] *= -1
    result = evaluate(pool, data, detailed=False)
    assert (
        result["number_low15"] is None and result["frame_holdout"]["primary"]["word_low15"] is None
    )
    for method in result["frame_holdout"]["primary"]["weightings"].values():
        assert method["supported_markers"] == 3 and method["supported_bits"] == 15


def test_live_and_replay_skip_the_legacy_half_word_fit(monkeypatch):
    pool, data = setup_carriers()
    times = np.arange(len(data)) * 13_333 + 222
    seen = np.ones(len(data), bool)
    zero = np.zeros_like(data)
    pool.timing_track = lambda *_: (times, np.zeros(len(times)), seen, {})

    def extract(_iq, times_in, _offsets, _sss, phase_null=False):
        return (
            data if not phase_null and np.array_equal(times, times_in) else zero,
            zero,
            np.full(len(times), 0.8),
        )

    pool.extract = extract
    reader = SimpleNamespace(
        pool=pool,
        acquire=lambda *_: [None] * len(times),
        full_fit=lambda *_: pytest.fail("ADAPTID01 half fit ran"),
    )
    monkeypatch.setattr(receiver, "load_reader", lambda: (reader, None))
    iq = np.zeros((555000, 2), dtype="<i2")
    kw = dict(channel=2, actual_if_hz=1_308_476_562)
    fast = receiver.analyze_adaptid02_capture_leg(iq, **kw)
    replay = receiver.analyze_adaptid02_leg(iq, **kw)
    replay.pop("adaptid02")
    assert fast == replay
    assert fast["number_low15"] == 1197 and fast["activity_state"] == "id_confirmed_active"
    seen[7:] = False
    assert receiver.analyze_adaptid02_leg(iq, **kw)["activity_state"] == "unknown"
    quiet = receiver.analyze_adaptid02_leg(iq[:1], **kw)
    assert quiet["algorithm"] == "ADAPTID02" and quiet["adaptid02"]["status"] == "unavailable"


def test_good_zero_id_survives_failure_in_supporting_phase_diagnostics(monkeypatch):
    pool, data = setup_carriers()
    data[:, 15:30] = data[:, 15:30] * (1 - 2 * ((1197 >> BITS) & 1))

    def broken(*_):
        raise RuntimeError("support display unavailable")

    monkeypatch.setattr(adaptid02, "diagnostics", broken)
    r = evaluate(pool, data)
    assert r["number_low15"] == 0 and r["status"] == "conditional_low15"
    assert r["adaptid02"]["status"] == "error"
