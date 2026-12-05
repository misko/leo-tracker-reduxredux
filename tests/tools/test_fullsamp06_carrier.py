from pathlib import Path

import numpy as np
import pytest

from tools.rooftop_burst_replay import fullsamp06_carrier as carrier


@pytest.fixture
def soft():
    return np.random.default_rng(2506).uniform(-1, 1, size=(11, 2, 4, 3, 64)).astype("f4")


def test_pinned_model_and_checksum(tmp_path: Path):
    model = carrier.load_model()
    assert np.asarray(model["coefficients"]).shape == (3, 16, 6)
    assert len(model["direct_thresholds"]) == 3
    altered = tmp_path / "altered.json"
    altered.write_bytes(carrier.MODEL.read_bytes() + b" ")
    with pytest.raises(ValueError, match="digest mismatch"):
        carrier.load_model(altered)


def test_unsigned_magnitudes_do_not_expose_bit_polarity(soft):
    model = carrier.load_model()
    flipped = soft.copy()
    flipped[:, :, 0, 0, 9] *= -1
    old = carrier.read_low(soft, model, 0)
    after = carrier.read_low(flipped, model, 0)
    old[:, 0, 9] *= -1
    np.testing.assert_array_equal(after, old)


def test_placement_symmetry_and_physical_frame_isolation(soft):
    model = carrier.load_model()
    order = [3, 2, 0, 1]
    for placement in range(4):
        remapped = soft[:, :, order]
        at = order.index(placement)
        np.testing.assert_array_equal(
            carrier.read_low(soft, model, placement), carrier.read_low(remapped, model, at)
        )
        np.testing.assert_array_equal(
            carrier.baseline_calls(soft, placement), carrier.baseline_calls(remapped, at)
        )
        np.testing.assert_array_equal(
            carrier.direct_calls(soft, model, placement), carrier.direct_calls(remapped, model, at)
        )
    selected = np.array([0, 3, 7])
    np.testing.assert_array_equal(
        carrier.training_soft(soft, model)[selected], carrier.training_soft(soft[selected], model)
    )
    np.testing.assert_array_equal(
        carrier.training_soft(soft, model)[:, :, 16:],
        np.clip(soft[:, :, 0].mean(axis=1, dtype=np.float32), -1.0, 1.0)[:, :, 16:],
    )


def test_gate_abstains_on_missing_carriers_and_zero_evidence(soft):
    model = carrier.load_model()
    soft[:, :, 0, 0, 9] = np.nan
    assert not carrier.baseline_calls(soft)[:, 0, 9].any()
    assert not carrier.direct_calls(soft, model)[:, 0, 9].any()
    assert not carrier.direct_calls(np.zeros_like(soft), model).any()
    with pytest.raises(ValueError, match="Expected soft"):
        carrier.read_low(soft[:, 0], model)
