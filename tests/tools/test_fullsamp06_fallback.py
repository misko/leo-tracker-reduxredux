import numpy as np
import pytest

from tools.rooftop_burst_replay import fullsamp06, fullsamp06_symmetric, fullsamp06_trajectory


def test_original_and_unavailable_folds_do_not_run_symmetric_search(monkeypatch):
    fold = np.repeat(np.arange(4), 4)
    time = np.arange(16) / 16
    original = np.flatnonzero(fold == 0)
    state = np.arange(9, dtype=float).reshape(3, 3)
    xyz = [[1.225, -245.55, 0.00001]] * len(original)
    rows = [
        dict(held_fold=i, status=status)
        for i, status in enumerate(
            ["paired", "no_paired_seed", "insufficient_clean_frames", "no_paired_seed"]
        )
    ]
    for k, v in zip(
        ("candidate_position_m", "candidate_velocity_mps", "candidate_acceleration_mps2"),
        state,
        strict=True,
    ):
        rows[0][k] = v.tolist()
    reference = dict(held_rows=original.tolist(), candidate_xyz_m=xyz, states=rows)
    measured = np.ones((16, 2, 4, 3, 64), np.float32)
    measured[4, 0, 0, 2, 0] = -1
    calls = []

    def fit(t, target, *args):
        calls.append(t.copy())
        return state if len(calls) == 1 else None

    monkeypatch.setattr(fullsamp06_symmetric, "fit", fit)
    result = fullsamp06_trajectory.select(
        reference, time, fold, measured, measured[:, 1, 0], [], []
    )
    np.testing.assert_array_equal(calls, [time[fold != i] - 0.5 for i in (1, 3)])
    assert (
        result["row_source"] == ["original"] * 4 + ["symmetric_fallback"] * 4 + ["unavailable"] * 8
    )
    assert result["original_frames"] == 4 and result["fallback_frames"] == 4
    assert result["fallback_rows"] == [4, 5, 6, 7]
    np.testing.assert_array_equal(
        np.array(result["xyz_m"][:4]).view("u8"), np.array(xyz).view("u8")
    )
    assert result["fallback_target_qualified_hex"][0] == ["ffffffffffffffff"] * 2 + [
        "fffffffffffffffe"
    ]
    words = np.array(result["xyz_m"][4:]).view("u8")
    for i, (mask, qualified) in enumerate(
        zip(
            result["fallback_target_matched_hex"],
            result["fallback_target_qualified_hex"],
            strict=True,
        )
    ):
        for j in range(3):
            assert int(mask[j], 16) == int(~words[i, j]) & int(qualified[j], 16)
    matched = np.array(result["fallback_matched_counts"])[0]
    assert matched.sum() == sum(
        int(s, 16).bit_count() for row in result["fallback_target_matched_hex"] for s in row
    )
    assert result["per_fold"][-1]["reason"] == "no_symmetric_fit"


def test_receiver_identity_and_missing_bounded_reader_are_explicit():
    measured = np.ones((1, 2, 4, 3, 64), np.float32)
    rows = [dict(held_fold=i, status="no_paired_seed") for i in range(4)]
    original = dict(held_rows=[], candidate_xyz_m=[], states=rows)
    args = (original, np.array([0.5]), np.array([1]), measured)
    out = fullsamp06_trajectory.select(*args, None, [], [])
    assert out["unavailable_frames"] == 1
    assert out["per_fold"][1]["reason"] == "bounded_secondary_unavailable"
    assert not out["fallback_target_matched_hex"]
    bad = measured[:, 1, 0].copy()
    bad[0, 0, 0] *= -1
    with pytest.raises(ValueError, match="frame measurements"):
        fullsamp06_trajectory.select(*args, bad, [], [])


def test_symmetric_solver_recovers_noiseless_noncircular_training_state():
    orbit = fullsamp06_symmetric
    p = orbit.joint.SITE * 1.076
    v = orbit.circular_projection(p[None], np.array([[4200.0, -5000.0, -2200.0]]))[
        0
    ] * 0.993 + 75 * p / np.linalg.norm(p)
    a = orbit.joint.acceleration(p, v)
    t = np.sort(np.random.default_rng(163).choice(750, 72, replace=False)) / 750 - 0.5
    xyz = np.ascontiguousarray(p + t[:, None] * v + 0.5 * t[:, None] ** 2 * a)
    signs = 1.0 - 2.0 * ((xyz.view("u8")[..., None] >> np.arange(64, dtype="u8")) & 1)
    result = orbit.fit(t, signs, fullsamp06.OFFSETS, fullsamp06.STEPS_M + fullsamp06.EXTRA_STEPS_M)
    assert np.linalg.norm(result[0] - p) < 0.1 and np.linalg.norm(result[1] - v) < 0.1
    for j in range(3):
        missing = signs.copy()
        missing[:, j] = 0
        assert orbit.fit(t, missing, fullsamp06.OFFSETS, fullsamp06.STEPS_M) is None
