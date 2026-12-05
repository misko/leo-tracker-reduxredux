"""Inner split isolation and midpoint-score invariants for the second X/Y velocity seed."""

import numpy as np

from tools.rooftop_burst_replay import fullsamp06_seed as seed


def test_inner_receiver_groups_are_repeatable_and_order_independent():
    millis = np.repeat(np.arange(31), 2)
    held = seed.inner_holdout("burst-1", millis)
    assert held.sum() == 16
    np.testing.assert_equal(held[::2], held[1::2])
    permutation = np.random.default_rng(42).permutation(len(millis))
    np.testing.assert_equal(held[permutation], seed.inner_holdout("burst-1", millis[permutation]))


def test_selection_bits_and_wrong_placements():
    time = np.linspace(-0.2, 0.3, 40)
    joint = seed.joint
    state = np.r_[joint.SITE + joint.NORMAL * joint.H0, [2300.0, -6000.0, 5000.0]]
    acceleration = joint.acceleration(state[:3], state[3:])
    position = state[:3] + time[:, None] * state[3:] + 0.5 * time[:, None] ** 2 * acceleration
    words = np.ascontiguousarray(position).view(np.uint64)
    signs = 1.0 - 2.0 * ((words[:, :, None] >> np.arange(64, dtype=np.uint64)) & 1)
    soft = np.zeros((len(time), 2, 4, 3, 64), dtype=np.float32)
    soft[:, :, 0] = signs[:, None]
    soft[..., :16] *= -1
    np.testing.assert_allclose(seed._scores(state, time, soft), [1, 1])
    soft[:, :, 1:] = signs[:, None, None]
    np.testing.assert_allclose(seed._scores(state, time, soft), [1, 0])


def test_inner_training_excludes_validation_frames_and_guard_checks_displaced_scores(monkeypatch):
    time = np.arange(40) / 1000.0
    millis = np.arange(40)
    held = seed.inner_holdout("burst", millis)
    soft = np.zeros((40, 2, 4, 3, 64), dtype=np.float32)
    soft[held] = 1
    state = np.arange(6, dtype=float)
    calls = []

    def alternate(train_time, train_soft, axes, incumbent):
        np.testing.assert_equal(train_time, time[~held])
        assert not np.any(train_soft)
        calls.append(incumbent)
        return incumbent + 1

    monkeypatch.setattr(seed, "_incumbent", lambda axes: state)
    monkeypatch.setattr(seed, "_alternate", alternate)
    monkeypatch.setattr(
        seed, "_scores", lambda candidate, t, s: np.array([candidate[0], -candidate[0]])
    )
    result, changed, reason, deltas = seed.select_fold(time, soft, millis, "burst", state)
    assert len(calls) == 1
    assert not changed and reason == "inner_kept_incumbent"
    np.testing.assert_equal(result, state)
    np.testing.assert_equal(deltas[:2], [1, -1])
    assert np.isnan(deltas[2:]).all()
