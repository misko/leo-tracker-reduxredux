from hashlib import sha256

import numpy as np
import pytest

from tools.rooftop_burst_replay import fullsamp05
from tools.rooftop_burst_replay import fullsamp05_windows as windows


def test_random_physical_labels_match_fs04_and_eighth_sample_boundaries():
    # Frozen FS04 millisecond assignment for two overlapping clocks in this acquisition.
    ms = np.arange(1000, dtype=np.int64)
    labels = windows.receiver_folds("20261203T151655Z-01", ms * 480_000)
    text = "".join(str(v) for v in labels).encode()
    assert (
        sha256(text).hexdigest()
        == "449f525d30e31a6c3f924eb30fb5559741617cd561c03ebfcf712ae5715eaa59"
    )
    np.testing.assert_array_equal(np.bincount(labels), [250] * 4)
    for offset in (1, 479_999):
        np.testing.assert_array_equal(
            windows.receiver_folds("20261203T151655Z-01", ms[::7] * 480_000 + offset),
            labels[::7],
        )
    with pytest.raises(ValueError, match="outside"):
        windows.receiver_folds("example", [480_000_000])


def test_two_readers_held_sign_and_equal_control_veto():
    soft = np.zeros((80, 2, 4, 3))
    soft[:, :, 0, 0] = -0.8
    soft[:, :, :2, 1] = -0.8
    soft[:, 0, 0, 2], soft[:, 1, 0, 2] = 1.0, -1.0
    soft[0, 0, 0, 0] = -0.54
    soft[1, 1, 0, 0] = 0.8
    soft[2, 1, 2, 0] = np.nan
    signs = windows.fit_scope(soft, np.arange(80) % 4)
    assert not signs[:3].any()
    assert np.all(signs[3:, 0, 0] == -1)
    assert not signs[:, 1:].any()
    assert not signs[..., 1:].any()


def test_whole_second_without_two_local_families_only_supports_cumulative():
    time = (np.arange(40) + 0.5) / 40
    fold = np.arange(40) % 4
    soft = np.zeros((40, 2, 4, 192))
    soft[:, :, 0, [0, 63, 128 + 48]] = -1
    core, strict = windows.proposals(soft, time, fold)
    masks, ones = fullsamp05.upper_words(core)
    np.testing.assert_array_equal(masks, ones)
    assert np.all(masks[:, 0, :] == np.array([1 << 63, 0, 1 << 48], np.uint64))
    assert not masks[:, 1:].any()
    assert not strict.any()
    assert windows.edges(350)[-1] == (0.65, 1.0)


def test_blank_only_overlay_preserves_conflicts_and_strict_is_a_flag():
    mask = np.array([[3, 0, 0], [1 << 63, 1 << 63, 0], [0, 0, 0]], dtype=np.uint64)
    ones = np.array([[2, 0, 0], [0, 1 << 63, 0], [0, 0, 0]], dtype=np.uint64)
    native = [1, 2]
    core = np.zeros((2, 4, 48), dtype=np.int8)
    strict = np.zeros_like(core)
    core[:, 0, 15] = -1
    strict[:, 0, 15] = -1
    strict[:, 0, 47] = -1  # An independent strict result never populates a blank by itself.
    core[1, 1, 47] = 1
    axes = fullsamp05.summarize(mask, ones, native, core, strict, np.ones((2, 3, 64), bool))
    assert [int(s, 16) for s in axes["X"]["promoted_mask_hex"]] == [3, 1 << 63, 1 << 63]
    assert [int(s, 16) for s in axes["X"]["promoted_ones_hex"]] == [2, 0, 1 << 63]
    counts = axes["X"]["counts_by_bit"]
    assert counts["opposite"][63] == counts["strict_supported"][63] == counts["added"][63] == 1
    assert counts["strict_added"] == counts["added"]
    assert axes["X"]["placement_blank_counts_by_bit"]["core_upper"][0] == counts["added"]
    assert sum(axes["Z"]["counts_by_bit"]["added"]) == 0
    assert axes["Z"]["placement_counts_by_bit"]["core_upper"][1][63] == 1


def test_reference_requires_same_physical_counter_and_z_sign():
    z = dict(
        constant_sign_candidates=dict(zero_indices=[0, 1], one_indices=[2]),
        frames=[
            dict(
                slot=5,
                first_sample_counter=80,
                fractional_sample=0.25,
                agreeing_mask="07",
                agreeing_ones="06",
            )
        ],
    )
    baseline = dict(slot=[5], axes={"Y": dict(corroborated_mask_hex=["0f"], one_bits_hex=["0a"])})
    m, o = fullsamp05.reference_words([3, 5], [9, 642], baseline, z)
    np.testing.assert_array_equal(m, [[0, 0, 0], [0, 15, 5]])
    np.testing.assert_array_equal(o, [[0, 0, 0], [0, 10, 4]])
    with pytest.raises(ValueError, match="counter"):
        fullsamp05.reference_words([3, 5], [9, 641], baseline, z)


def test_empty_clock_has_zero_proposals():
    core, strict = windows.proposals(np.empty((0, 2, 4, 192)), np.zeros(0), np.zeros(0, np.int8))
    assert core.shape == strict.shape == (0, 4, 48)
    assert fullsamp05.upper_words(core)[0].shape == (0, 4, 3)
