import numpy as np
import pytest

from tools.rooftop_burst_replay import stable_x, stable_x_random, xy_motion


def observations(n):
    return np.zeros((n, len(stable_x.METHODS), len(stable_x.ARMS), 64))


def test_random_stable_signs_keep_frames_together_and_compare_independent_controls():
    slots = np.arange(24) * 6
    times = slots / 750
    data = observations(len(slots))
    data[:, :, 0, 63] = -1
    data[:, :, 0, 0] = 0.2
    data[:, :, 1, 0] = -0.6  # A control trained on its own sign wins this bit.
    data[:, :, :2, 32] = 1  # Ties cannot produce a call.
    source = "b" * 64
    r = stable_x_random.infer_random("burst", 2, slots, data, source, times=times, clock_count=2)
    assert r["status"] == "analyzed" and r["manifest_sha256"] == source
    assert r["slot"] == slots.tolist() and r["seeds"] == list(xy_motion.SEEDS)
    assert r["method"] == stable_x_random.METHOD
    for seed, fold in zip(r["seeds"], r["folds"], strict=True):
        np.testing.assert_array_equal(fold, xy_motion.frame_folds("burst", 2, slots, seed))
        assert np.count_nonzero(np.diff(fold)) > 3
    for placement in r["methods"].values():
        assert placement["target"] == [
            dict(bit=63, value=1, weakest_held_margin=1.0, family_p=2 / 2048)
        ]
        assert [x["bit"] for x in placement["following_symbol"]] == [0]
        assert placement["following_symbol"][0]["value"] == 1
    # Calling order has no effect on the assignments to physical frame IDs.
    reversed_result = stable_x_random.infer_random(
        "burst", 2, slots[::-1], data[::-1], source, times=times[::-1], clock_count=2
    )
    assert reversed_result["methods"] == r["methods"]
    assert reversed_result["folds"] == [f[::-1] for f in r["folds"]]


def test_bad_held_fold_rejects_a_bit_even_with_a_strong_pooled_sign():
    slots = np.arange(48)
    folds = xy_motion.frame_folds("burst", 1, slots, xy_motion.SEEDS[0])
    data = observations(len(slots))
    data[:, :, 0, 52] = 1
    data[folds == 1, :, 0, 52] = -1
    assert data[:, 0, 0, 52].mean() > 0
    r = stable_x_random.infer_random(
        "burst", 1, slots, data, "e" * 64, times=slots / 250, clock_count=1
    )
    assert not r["methods"]["17_unit"]["target"]


def test_single_correlated_interval_cannot_certify_a_stable_sign():
    slots = np.arange(24)
    data = observations(len(slots))
    data[:, :, 0, 63] = 1
    r = stable_x_random.infer_random(
        "burst", 1, slots, data, "f" * 64, times=slots / 750, clock_count=1
    )
    assert all(set(split) == {0, 1, 2, 3} for split in r["folds"])
    assert len(set(r["family_test"]["noise_cluster"])) == 2
    assert not r["methods"]["17_unit"]["target"]


@pytest.mark.parametrize("n", [0, 23])
def test_sparse_clock_records_memberships_and_abstains(n):
    slots = np.arange(n)
    r = stable_x_random.infer_random(
        "burst", 1, slots, observations(n), "a" * 64, times=slots / 750, clock_count=1
    )
    assert r["status"] == "insufficient_frames" and r["frames"] == n
    assert all(len(f) == n for f in r["folds"])
    assert all(not rows for placements in r["methods"].values() for rows in placements.values())


def test_duplicate_physical_slots_cannot_enter_multiple_folds():
    with pytest.raises(ValueError, match="unique physical slots"):
        stable_x_random.infer_random(
            "burst",
            3,
            np.zeros(24, int),
            observations(24),
            "b" * 64,
            times=np.arange(24) / 750,
            clock_count=3,
        )
