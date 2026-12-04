import numpy as np

from tools.rooftop_burst_replay import second_motion_order as motion
from tools.rooftop_burst_replay import velocity_prior


def test_models_reproduce_held_binary64_signs_and_keep_zero_jerk_candidate():
    t = np.linspace(-0.47, 0.47, 54)
    seed = np.array([2_985_371.3, -1840.4, 6.13])
    pos = seed[0] + (seed[1] * t + seed[2] * (0.5 * t * t))
    soft = velocity_prior.signs(pos)
    train = np.random.default_rng(2303).permutation(len(t))[:40]
    held = np.ones(len(t), bool)
    held[train] = False
    linear, quad, cubic = motion.nested(seed, t[train], soft[train])
    assert np.array_equal(motion.predicted_signs(quad, t[held]), soft[held, 20:37])
    assert np.array_equal(quad, cubic)
    assert np.mean(motion.predicted_signs(linear, t[held]) == soft[held, 20:37]) < 0.9


def test_zero_soft_measurements_are_erasures_and_each_frame_scored_three_times(monkeypatch):
    times = np.linspace(-0.49, 0.49, 48)
    seed = np.array([3_456_789.0, 123.0, 0.0])
    soft = velocity_prior.signs(seed[0] + seed[1] * times)
    soft[:, 25] = 0.0
    common = soft.copy()
    common[:, 20:37] = 0.0
    folds = np.stack([np.random.default_rng(s).permutation(len(times)) % 4 for s in range(3)])

    def exact(train_seed, train_time, train_soft):
        assert len(train_time) == len(train_soft) == 36
        return [np.r_[train_seed, 0.0]] * 3

    monkeypatch.setattr(motion, "nested", exact)
    result = motion.evaluate_axis(
        times, folds, np.broadcast_to(seed, (3, 4, 3)), soft, common, True
    )
    for model in result.values():
        assert model["joint129_correct"] == model["joint129_scored"] == 3 * 48 * 16
        assert model["joint129_agreement"] == 1.0
        assert model["sss17_agreement"] is None
        assert model["sss17_scored"] == 0
        assert model["velocity_mps"] == 123.0


def test_empty_recovery_keeps_recording_analyzable(tmp_path):
    assert motion.measure(tmp_path, {"clocks": []}) == {}
    assert motion.measure(tmp_path, {"clocks": [{"clock": 2}]})[2]["status"] == "unavailable"
