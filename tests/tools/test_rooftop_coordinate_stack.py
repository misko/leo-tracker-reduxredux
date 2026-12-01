import numpy as np
import pytest

from tools.rooftop_burst_replay import coordinate_stack, payload


def test_xyz_support_uses_held_frames_and_preserves_within_cluster_correlations():
    groups = np.tile([1, 0, 0, 1], 12)
    clusters = np.repeat(np.arange(12), 4)
    values = np.full((len(groups), 5, 192), np.nan)
    values[:, :, :2] = 0
    values[:, 0, 0] = -1
    values[:, 0, 1] = np.where(groups == 0, -1, 1)
    hit, miss = coordinate_stack.assess(values, groups, clusters, family=24)
    assert hit["axis"] == "X" and hit["bit_lsb0"] == 0 and hit["hypothesis"] == 1
    assert hit["passes"] and hit["adjusted_p"] == pytest.approx(24 * 2 / 2**12)
    assert miss["nominal_halves"] == [-1, 1] and not miss["passes"]
    # Four physical noise clusters allow only sixteen independent sign flips,
    # even when each cluster has many frames in both random groups.
    noisy, _ = coordinate_stack.assess(values, groups, clusters // 3, family=1)
    assert not noisy["passes"] and noisy["adjusted_p"] == pytest.approx(2 / 16)
    assert coordinate_stack.assess(values, groups, np.zeros(len(groups)), 1) == []


def test_frame_sets_preserve_physical_slot_and_sync_group_on_refinement():
    hit = dict(sample_index=30.125, sync=[0.4, 0.4], cfo_hz=5, accepted=True)
    slots = [
        dict(slot=0, fold=3, seed=dict(hit, sample_index=30), target=hit),
        dict(slot=1, fold=2, seed=None, target=dict(hit, sample_index=80_030.125)),
    ]
    groups = payload.frame_groups(slots)
    assert groups["seeds"][0]["slot"] == groups["overlap"][0]["slot"] == 0
    assert groups["seeds"][0]["fold"] == groups["overlap"][0]["fold"] == 3
    assert [(r["slot"], r["fold"]) for r in groups["recovered"]] == [(0, 3), (1, 2)]
    assert groups["new"] == groups["recovered"][1:]
    with pytest.raises(ValueError, match="contiguous"):
        payload.frame_groups(slots[::-1])
