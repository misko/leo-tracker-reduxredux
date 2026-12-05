import numpy as np
import pytest

from tools.rooftop_burst_replay import fullsamp06_joint as joint
from tools.rooftop_burst_replay import fullsamp07 as draft
from tools.rooftop_burst_replay import fullsamp07_pairs as pairs


def data():
    rng = np.random.default_rng(93)
    t = np.sort(rng.choice(750, 54, replace=False)) / 750 - 0.5
    p = joint.SITE + joint.H0 * joint.NORMAL
    v = pairs.symmetric.circular_projection(p[None], np.array([[4000.0, -5000.0, 2400.0]]))[0]
    a = joint.acceleration(p, v)
    xyz = np.ascontiguousarray(p + t[:, None] * v + 0.5 * t[:, None] ** 2 * a)
    obs = 1 - 2 * ((xyz.view("u8")[..., None] >> draft.BITS) & 1).astype(float)
    return t, p, v, obs


@pytest.mark.parametrize("order", pairs.ORDERS)
def test_ellipsoidal_shell_and_signed_geodetic_height_rate(order):
    p = joint.SITE + joint.H0 * joint.NORMAL
    v = np.array([7100.0, -4600.0, 1400.0])
    v -= v @ joint.NORMAL * joint.NORMAL
    v *= 7500 / np.linalg.norm(v)
    v += 25.0 * joint.NORMAL
    pool = [np.array([[pi, vi]]) for pi, vi in zip(p, v, strict=True)]
    bank = pairs.pair_bank(pool, order)
    assert np.isfinite(joint.orbit_prior(bank)).all()
    best = np.argmin(
        np.linalg.norm(bank[:, :3] - p, axis=1) + np.linalg.norm(bank[:, 3:] - v, axis=1)
    )
    # The original four-iteration inverse geodetic latitude is sub-millimetre here.
    np.testing.assert_allclose(bank[best, :3], p, rtol=0, atol=0.001)
    np.testing.assert_allclose(bank[best, 3:], v, rtol=0, atol=1e-6)


def test_original_xy_seed_fixture_and_joint_scores_on_complete_states():
    t, p, v, obs = data()
    axes = [joint.Axis(t, obs[:, j]) for j in range(3)]
    bank = joint.seed_bank(joint.axis_pool(axes[0], 0), joint.axis_pool(axes[1], 1))
    point, score = joint.search_arm(bank, axes, 1.0)
    # Computed on the pinned original FULLSAMP06 release at 94930535270f.
    vals = [
        "-0x1.63bd010000000p+21", "-0x1.175a148000000p+22", "0x1.ff793719e60aep+21",
        "0x1.8a88000000000p+12", "-0x1.b2d4000000000p+11", "0x1.2750b1e91f3a9p+9",
    ]
    np.testing.assert_allclose(point, [float.fromhex(v) for v in vals], rtol=0, atol=1e-8)
    assert abs(score - float.fromhex("0x1.7675ad6d4b1d5p+1")) < 1e-10
    states, selected, scores, sizes = pairs.fit(t[::-1], obs[::-1], draft.OFFSETS, draft.STEPS_M)
    assert selected == np.argmax(scores)
    assert sizes.tolist() == [len(bank), 40039, 26121]
    for i, (pos, vel, acc) in enumerate(states):
        np.testing.assert_allclose(pos, p, rtol=0, atol=1e-7)
        np.testing.assert_allclose(vel, v, rtol=0, atol=1e-7)
        np.testing.assert_allclose(acc, joint.acceleration(pos, vel), rtol=0, atol=1e-12)
        score = joint.orbit_prior(np.r_[pos, vel][None])[0]
        for j, axis in enumerate(axes):
            score += axis.score(pos[j : j + 1], vel[j : j + 1], acc[j : j + 1], 0.0625, 10_000)[0]
        assert scores[i] == pytest.approx(score, abs=1e-12)


@pytest.mark.parametrize("axis", range(3))
def test_pair_needs_both_seed_axes_and_missing_axis_can_be_inferred(axis):
    t, _, _, obs = data()
    obs[:, axis] = 0
    states, winner, scores, sizes = pairs.fit(t, obs, draft.OFFSETS, ())
    eligible = np.array([order[2] == axis for order in pairs.ORDERS])
    assert winner == np.flatnonzero(eligible)[0]
    np.testing.assert_array_equal(np.isfinite(scores), eligible)
    np.testing.assert_array_equal(np.isfinite(states).all(axis=(1, 2)), eligible)
    np.testing.assert_array_equal(sizes > 0, eligible)


def test_empty_invalid_and_insufficient_measurements():
    t = np.arange(5) / 10.0
    obs = np.zeros((5, 3, 64))
    states, winner, scores, sizes = pairs.fit(t, obs, draft.OFFSETS, ())
    assert winner == -1 and np.isnan(states).all() and np.isneginf(scores).all() and not sizes.any()
    assert pairs.fit(t[:0], obs[:0], draft.OFFSETS, ())[1] == -1
    with pytest.raises(ValueError, match="centered"):
        pairs.fit(t + 1, obs, draft.OFFSETS, ())
    with pytest.raises(ValueError, match="64 bits"):
        pairs.fit(t, obs[:, :, :63], draft.OFFSETS, ())
