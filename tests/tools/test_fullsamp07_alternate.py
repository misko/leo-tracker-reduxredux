import json

import numpy as np
import pytest

from tools.rooftop_burst_replay import fullsamp06_joint as joint
from tools.rooftop_burst_replay import fullsamp06_seed as seed
from tools.rooftop_burst_replay import fullsamp07 as draft
from tools.rooftop_burst_replay import fullsamp07_alternate as alternate
from tools.rooftop_burst_replay import fullsamp07_pairs as pairs
from tools.rooftop_burst_replay import velocity_prior


def example():
    rng = np.random.default_rng(93)
    t = np.sort(rng.choice(750, 54, replace=False)) / 750 - 0.5
    p = joint.SITE + joint.H0 * joint.NORMAL
    v = pairs.symmetric.circular_projection(p[None], np.array([[4000.0, -5000.0, 2400.0]]))[0]
    a = joint.acceleration(p, v)
    q = np.ascontiguousarray(p + t[:, None] * v + 0.5 * t[:, None] ** 2 * a)
    target = 1 - 2 * ((q.view("u8")[..., None] >> draft.BITS) & 1).astype(float)
    soft = np.zeros((len(t), 2, 4, 3, 64), dtype="f4")
    soft[:, :, 0] = target[:, None]
    return t, soft


def test_empirical_marginals_use_the_same_pre_capture_archive_on_every_axis():
    archived = json.loads(velocity_prior.PRIOR_PATH.read_text())
    extended = velocity_prior.prior_document(alternate.PRIOR_PATH)
    for k in archived.keys() - {"counts"}:
        assert extended[k] == archived[k]
    for j in "XY":
        assert extended["counts"][j] == archived["counts"][j]
    z = extended["counts"]["Z"]
    assert sum(z) == 31_143_906 and z != extended["counts"]["X"] and z != extended["counts"]["Y"]
    edges, weights = velocity_prior.log_prior(str(alternate.PRIOR_PATH), "Z")
    assert edges.shape == weights.shape == (64,) and np.isfinite(weights).all()


def test_original_xy_alternate_reproduces_fullsamp06_before_any_new_joint_selection():
    t, soft = example()
    bases, axes, _ = alternate._bases(t, soft, False)
    old = seed._incumbent(axes)
    np.testing.assert_array_equal(old, bases[0, :2].ravel())
    original_alternate = seed._alternate(t, soft, axes, old)
    assert original_alternate is not None
    result = alternate._alternates(t, soft, axes, bases, np.array([0, 1, 2]))
    np.testing.assert_array_equal(original_alternate, result[0, :2].ravel())
    assert np.isfinite(result).all()
    for candidate in result:
        np.testing.assert_allclose(candidate[2], joint.acceleration(candidate[0], candidate[1]))


def test_prefix_lineage_and_two_positive_inner_gains(monkeypatch):
    t, soft = example()
    ms = np.rint((t + 0.5) * 480_000_000).astype("i8") // 480_000
    inner = seed.inner_holdout("test", ms)
    fake = np.ones((3, 3))
    missing = np.full((3, 3, 3), np.nan)
    original = np.concatenate((missing, fake[None]))
    calls = []

    def bases(time, observed, outer):
        correct = np.ones(len(t), bool) if outer else ~inner
        np.testing.assert_array_equal(time, t[correct])
        np.testing.assert_array_equal(observed, soft[correct])
        return original.copy(), [], []

    def alternate_states(time, observed, axes, states, anchors):
        np.testing.assert_array_equal(anchors, [3, 3, 3])
        calls.append(len(time))
        return np.stack([fake * 2, fake * 3, fake * 4])

    monkeypatch.setattr(alternate, "_bases", bases)
    monkeypatch.setattr(alternate, "_alternates", alternate_states)
    monkeypatch.setattr(alternate, "_scores", lambda s, axes: s[:, 0, 0])
    monkeypatch.setattr(alternate.symmetric, "fit", lambda *a: fake)
    monkeypatch.setattr(alternate.symmetric, "refine", lambda s, *a: s)
    # Z-family target score has the largest gain, but its displaced-control gain is negative.
    monkeypatch.setattr(seed, "_scores", lambda s, *a: np.array([s[0], -1 if s[0] == 4 else s[0]]))
    result = alternate.fit("test", t, ms, soft, missing, fake)
    assert calls == [len(t), int((~inner).sum())]
    np.testing.assert_array_equal(result["eligible"], [0, 0, 0, 1, 1, 1, 0])
    assert result["winner"] == 5 and result["strict_winner"] == -1
    assert result["reason"].tolist() == ["alternate", "alternate", "inner_kept_incumbent"]
    np.testing.assert_array_equal(result["inner_anchor_index"], [3, 3, 3])
    np.testing.assert_array_equal(result["anchor_index"], [3, 3, 3])
    with pytest.raises(ValueError, match="millisecond"):
        alternate.fit("test", t, ms + 1, soft, missing, fake)
