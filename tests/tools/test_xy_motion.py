import json
from types import SimpleNamespace

import numpy as np

from tools.rooftop_burst_replay import stable_x, xy_motion


def test_shared_fft_reads_axis_order_controls_and_missing_y_sites(monkeypatch):
    phases = np.array([1, 1j, -1, -1j, 1 + 1j])
    available = np.ones(4096, dtype=bool)
    y_sites = stable_x.fields.BASE + 8 * stable_x.LAYOUT + stable_x.fields.AXES[1]
    available[y_sites[7]] = False
    monkeypatch.setattr(stable_x, "coordinate_phasors", lambda p, layout: p)
    reader = SimpleNamespace(arc=SimpleNamespace(covered=lambda data, cfo: available))
    visited = []

    def products_at(reader, position, cfo):
        visited.append(position)
        for method in (0, 1):
            p = np.empty((2, 3, 64), dtype=complex)
            for symbol in (0, 1):
                for axis in (0, 1, 2):
                    p[symbol, axis] = phases[(position + method + symbol + axis) % len(phases)]
            yield p

    x, y = stable_x.measure_xy_evidence(reader, [0], [0.0], [(2, 3)], products_at=products_at)
    assert visited == [0, 2, 3]
    x_tones, y_tones = phases[[1, 2, 3, 4]], phases[[2, 3, 4, 0]]
    np.testing.assert_allclose(x[0, 1, :, 7], x_tones.real / abs(x_tones))
    np.testing.assert_allclose(y[0, :, 0], y_tones.real / abs(y_tones))
    assert np.isnan(y[0, :, 7]).all() and np.isfinite(y).sum() == 4 * 63


def test_fold_membership_and_static_baseline_exclude_each_held_frame():
    slots = np.arange(53)
    folds = xy_motion.frame_folds("burst", 2, slots, xy_motion.SEED)
    np.testing.assert_array_equal(
        folds, xy_motion.frame_folds("burst", 2, slots[::-1], xy_motion.SEED)[::-1]
    )
    assert np.ptp(np.bincount(folds)) == 1
    assert not np.array_equal(folds, xy_motion.frame_folds("burst", 1, slots, xy_motion.SEED))
    assert not np.array_equal(folds, xy_motion.frame_folds("burst", 2, slots, xy_motion.SEEDS[1]))
    obs = np.ones((len(slots), 4, 35))
    obs[folds == 2] = -10
    signs = xy_motion.free_signs(obs, folds)
    assert (signs[folds == 2] == 1).all() and (signs[folds != 2] == -1).all()
    rows = [
        {
            "arm": arm,
            "fold": fold,
            "static": {"x_m": float(fold), "v_mps": 0.0},
            "moving": {"x_m": float(fold), "v_mps": -100.0},
        }
        for fold in range(4)
        for arm in xy_motion.fit.ARMS
    ]
    pos = xy_motion.held_predictions({"folds": rows}, slots / 1000, folds)
    np.testing.assert_array_equal(pos[:, 0, 0], folds)
    np.testing.assert_allclose(pos[:, 0, 1], folds - slots / 10)


def test_all_folds_must_separate_from_controls_and_both_changing_signs_need_support():
    folds = np.repeat(np.arange(4), 8)
    obs = np.zeros((32, 4, 3))
    signs = np.ones_like(obs)
    signs[::2, 0, :2] = -1
    obs[:, 0] = signs[:, 0]
    obs[folds == 1, 2, 1] = 1
    result = xy_motion.evaluate(signs, obs, folds)
    np.testing.assert_array_equal(result["supported"][0], [True, False, True])
    np.testing.assert_array_equal(result["changing"][0], [True, False, False])
    np.testing.assert_array_equal(result["agreement"][0], [1, 1, 1])


def test_clock_missing_clean_frames_or_frequency_coverage_skips_native_search(monkeypatch):
    def fail():
        raise AssertionError("empty measurement should not compile a grid")

    monkeypatch.setattr(xy_motion, "native_grid", fail)
    for total, uncovered, status in (
        (0, 0, "insufficient_frames"),
        (23, 0, "insufficient_frames"),
        (24, 1, "incomplete_coverage"),
    ):
        obs = np.zeros((total, 2, 4, 64))
        obs[:uncovered, 1, :, 7] = np.nan
        result = xy_motion.analyze(
            "demo",
            1,
            dict(times=np.arange(total) / 750, eligible=np.ones(total, bool), xy_evidence=obs),
        )
        assert result["status"] == status and result["eligible_frames"] == total - uncovered
        assert result["axes"] == {} and result["reason"]
        json.dumps(result, allow_nan=False)


def test_synthetic_moving_template_reproduces_held_words_with_rejected_frame(monkeypatch):
    midpoint, speed = -3_000_000.0, 4500.0
    n = 150
    times = np.arange(n) / 750
    eligible = np.ones(n, bool)
    eligible[9] = False
    t = times[eligible] - 0.1
    obs = np.zeros((len(t), 2, 4, 64))
    obs[:, :, 0] = xy_motion.fit.signs(midpoint + speed * t, np.arange(64))[:, None]
    searches = []

    def two_grids(lib, times, folds, measurements):
        searches.append(folds.copy())
        template = dict(static=dict(x_m=midpoint, v_mps=0), moving=dict(x_m=midpoint, v_mps=speed))
        return {
            "full": [dict(arm="target", **template)],
            "folds": [
                dict(arm=arm, fold=fold, **template)
                for arm in xy_motion.fit.ARMS
                for fold in range(4)
            ],
        }

    monkeypatch.setattr(xy_motion, "native_grid", lambda: None)
    monkeypatch.setattr(xy_motion.fit, "two_grids", two_grids)
    result = xy_motion.analyze("burst", 3, dict(times=times, eligible=eligible, xy_evidence=obs))
    assert json.loads(json.dumps(result, allow_nan=False)) == result
    assert result["eligible_frames"] == n - 1 and 9 not in result["slot"]
    assert len(searches) == 6
    for left, right in zip(searches[:3], searches[3:], strict=True):
        np.testing.assert_array_equal(left, right)
    for axis in ("X", "Y"):
        measured = result["axes"][axis]
        assert measured["velocity_mps"] == speed
        assert measured["bands"]["fit"]["moving"]["supported_bits"] == 27
        assert measured["bands"]["fit"]["moving"]["control_supported_bits"] == [0, 0, 0]
        assert measured["consensus_supported_bits"] == 27
        assert set(measured["consensus_indices"]["supported"]) == set(range(37, 64))
        assert measured["bands"]["fit"]["moving"]["score"] == 1
        np.testing.assert_equal(measured["held_target_m"]["moving"], midpoint + speed * t)
