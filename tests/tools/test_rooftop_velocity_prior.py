"""Validation of the offline experiment, independent of capture or external storage."""

import json

import numpy as np
import pytest

from tools.rooftop_burst_replay import velocity_prior as model


@pytest.fixture
def flat_prior(tmp_path):
    path = tmp_path / "uniform.json"
    path.write_text(
        json.dumps(
            dict(
                satellite_hours=64,
                counts={"X": [1] * 64, "Y": [1] * 64},
                bin_width_mps=250,
                bin_limits_mps=[-8000, 8000],
            )
        )
    )
    return path


def synthetic(n=80):
    rng = np.random.default_rng(402)
    time = np.arange(n) * 0.2 / n + 0.00035
    observed = rng.normal(0, 0.25, (n, 4, 64))
    # This on-grid positive control tests all 64 carriers. Real orbital
    # coordinates usually lie between grid points and have acceleration.
    mid, velocity = -2981444.75, -6000.0
    observed[:, 0] = 0.8 * model.signs(mid + velocity * (time - 0.1)) + 0.2 * observed[:, 0]
    folds = np.array(
        [model.xy_motion.frame_folds("synth", 1, range(n), s) for s in model.xy_motion.SEEDS]
    )
    return time, observed, folds


def test_native_all_fraction_signs_and_location_weights_equal_numpy(flat_prior):
    t, obs, folds = synthetic(32)
    search = model.Search(t - 0.1, obs, "X", flat_prior)
    x = np.array([-2981444.75, 2345678.25, -43712.5])
    v = np.array([6000.0, -2314.0, 0.0])
    train = np.flatnonzero(folds[0] != 0).astype(np.int32)
    mean = obs[train, 2].mean(axis=0)
    span = np.ptp(t)
    flat, prior = search.score(x, v, 2.0, train, 2, mean, span)
    expected = []
    for midpoint, speed in zip(x, v, strict=True):
        dynamic, anchor = model.bit_weights(model.exponent(midpoint), span, 2.0)
        per_frame = model.signs(midpoint + speed * (t[train] - 0.1))
        matched = ((per_frame[:, :52] * obs[train, 2, :52]) @ dynamic).mean()
        expected.append(
            matched + model.ANCHOR_WEIGHT * np.dot(model.signs(midpoint).ravel(), anchor * mean)
        )
        assert dynamic.min() > 0 and dynamic[0] < dynamic.max() / 1e10
        assert dynamic[51] < dynamic.max() / 20 and np.all(anchor[-12:] > 0)
    np.testing.assert_allclose(flat, expected, atol=1e-8)
    np.testing.assert_array_equal(flat, prior)


def test_held_inputs_cannot_alter_training_search(flat_prior):
    t, obs, folds = synthetic(40)
    held = folds[0] == 0
    original = model.Search(t - 0.1, obs, "X", flat_prior)
    corrupted = obs.copy()
    corrupted[held] = np.random.default_rng(5811).uniform(-1.0, 1.0, corrupted[held].shape)
    other = model.Search(t - 0.1, corrupted, "X", flat_prior)
    original_seeds = original.high_seeds(folds[0])
    changed_seeds = other.high_seeds(folds[0])
    np.testing.assert_array_equal(original_seeds[0], changed_seeds[0])
    for arm in range(4):
        expected = original.fit(held, arm, np.ptp(t), original_seeds[0, arm])
        actual = other.fit(held, arm, np.ptp(t), changed_seeds[0, arm])
        np.testing.assert_array_equal(expected, actual)


def test_on_grid_positive_control_recovers_true_held_words(flat_prior):
    t, obs, folds = synthetic()
    # Force a bit at the least-significant end to have continuously varying
    # measured signs unrelated to the model. Good upper bits cannot certify it.
    obs[::2, 0, 0] *= -1
    result = model.fit_axis(t, obs, folds, "Y", flat_prior)
    assert result["weighted"] == result["prior"]
    primary = result["weighted"]
    np.testing.assert_array_equal(np.array(primary["fold_velocity_mps"])[:, :, 0], -6000.0)
    assert primary["consensus_supported_bits"] == 63
    assert primary["consensus_indices"]["supported"] == list(range(1, 64))
    assert min(np.array(primary["held_gain_over_reverse"])[:, 0]) > 0.5
    assert primary["primary_exact_27"] == 80
    assert primary["primary_exact_64"] == 40


def test_abstains_for_too_few_frames_or_incomplete_xy_band():
    for n, bad, expected in [(12, 0, "insufficient_frames"), (30, 9, "incomplete_coverage")]:
        t, obs, _ = synthetic(n)
        evidence = np.stack((obs, obs), axis=1)
        evidence[:bad, 1, 0, 63] = np.nan
        data = dict(eligible=np.ones(n, bool), times=t, xy_evidence=evidence)
        legacy = model.xy_motion.analyze("test", 1, data)
        actual = model.analyze(data, legacy)
        assert actual["status"] == expected and actual["axes"] == {}
        assert actual["eligible_frames"] == n - bad and actual["reason"]
        assert actual["prior"]["satellite_hours"] == 31_143_906


def test_analyze_pairs_sparse_slot_ids_with_the_same_observations(monkeypatch):
    t, obs, _ = synthetic(32)
    slots = np.r_[np.arange(11), np.arange(14, 35)]
    eligible = np.zeros(36, bool)
    eligible[slots] = True
    times = np.full(36, np.nan)
    times[eligible] = t
    cubes = np.stack((obs, -obs), axis=1)
    cubes[1, 1, 0, 0] = np.nan
    good = slots != slots[1]
    folded = np.array(
        [model.xy_motion.frame_folds("test", 1, slots[good], s) for s in model.xy_motion.SEEDS]
    )
    legacy = dict(
        burst="test",
        clock=1,
        status="analyzed",
        eligible_frames=31,
        clean_frames=32,
        minimum_frames=24,
        seeds=list(model.xy_motion.SEEDS),
        time_origin_s=0.1,
        control_placements=["following_symbol", "displaced_342us", "displaced_620us"],
        slot=slots[good].tolist(),
        time_s=t[good].tolist(),
        folds=folded.tolist(),
        axes={"X": {}, "Y": {}},
    )
    data = dict(eligible=eligible, times=times, xy_evidence=cubes)

    def checked(ts, observed, assignments, axis, _legacy, *, midpoint_s):
        assert midpoint_s == 0.1
        np.testing.assert_array_equal(ts, t[good])
        np.testing.assert_array_equal(observed, cubes[good, "XY".index(axis)])
        np.testing.assert_array_equal(assignments, folded)
        return {"matched": True}

    monkeypatch.setattr(model, "analyze_axis", checked)
    assert model.analyze(data, legacy)["axes"] == {"X": {"matched": True}, "Y": {"matched": True}}
    with pytest.raises(ValueError, match="timestamps"):
        model.analyze(data, {**legacy, "slot": slots[:-1].tolist()})
