import numpy as np
import pytest

from tools.rooftop_burst_replay import periodic_fallback as periodic
from tools.rooftop_burst_replay import xy_motion


def observations():
    slots = np.delete(np.arange(160), [13, 17, 33, 61, 87])
    phase = 2 * np.pi * (0.13 * slots + 1.35 * ((slots - 79.5) / 79.5) ** 2) + 0.3
    truth = np.where(np.cos(phase) > 0, 1, -1)
    folds = np.array([xy_motion.frame_folds("test", 1, slots, seed) for seed in xy_motion.SEEDS])
    rng = np.random.default_rng(101)
    native = np.full((2, len(slots), 2, 4, 64), np.nan)
    following = np.full((2, len(slots), 2, 64), np.nan)
    for readout in range(2):
        native[readout, :, 0, 0, 20] = truth
        native[readout, :, 0, 1:, 20] = rng.normal(size=(len(slots), 3)) * 0.3
        following[readout, :, 0, 20] = rng.normal(size=len(slots)) * 0.3
    return truth, slots, folds, native, following


def test_native_phase_recovery_matches_held_signs_with_missing_slots():
    truth, slots, folds, native, following = observations()
    result = periodic.recover(slots, folds, *native, *following, {"X": [], "Y": []})
    assert set(result["X"]) == {20}
    assert result["Y"] == {}
    bit = result["X"][20]
    assert bit.methods == ("independent",)
    assert bit.evidence["independent"]["control_margin"] > 0
    measured = bit.signs != 0
    assert 0.8 < measured.mean() < 1.0
    np.testing.assert_array_equal(bit.signs[measured], truth[measured])


def test_fallback_preserves_physical_bits_and_rejects_advanced_control():
    truth, slots, folds, native, following = observations()
    output = periodic.recover(slots, folds, *native, *following, {"X": [20], "Y": []})
    assert output == {"X": {}, "Y": {}}
    following[:, :, 0, 20] = truth
    output = periodic.recover(slots, folds, *native, *following, {"X": [], "Y": []})
    assert output == {"X": {}, "Y": {}}


def test_adjacent_bit_fit_uses_only_the_training_rows():
    slots = np.delete(np.arange(158), [3, 16, 119])
    grid = periodic._SlotGrid(slots)
    train, held = periodic.screen_split(len(slots))
    rng = np.random.default_rng(432)
    soft = rng.uniform(-0.7, 0.7, (len(slots), 27))
    for bit in range(23, 27):
        phase = (2 ** (26 - bit)) * 2 * np.pi * (0.073 * slots + 0.25 * grid.quadratic[grid.index])
        soft[:, bit] = np.where(np.cos(phase + bit / 13) > 0, 1.0, -1.0)
    before = grid.forecast("adjacent", [23], train, soft)[23]
    assert np.mean(before[held] == soft[held, 23]) > 0.85
    soft[held] *= -1
    after = grid.forecast("adjacent", [23], train, soft)[23]
    np.testing.assert_array_equal(before, after)


def test_short_clock_abstains_and_mismatched_controls_are_rejected():
    _, slots, folds, native, following = observations()
    too_short = slice(55)
    args = (slots[too_short], folds[:, too_short], *native[:, too_short], *following[:, too_short])
    assert periodic.recover(*args, {"X": [], "Y": []}) == {"X": {}, "Y": {}}
    with pytest.raises(ValueError, match="share the frame and bit grid"):
        periodic.recover(slots, folds, *native, *following[:, :-1], {"X": [], "Y": []})
