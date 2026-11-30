import json
from math import log10, sqrt

import numpy as np
import pytest

from tools.rooftop_burst_replay.minute_quality import cp_quality, quality


def receipt():
    rows = [
        dict(
            adc_bits=12,
            complex_samples=1,
            components=2,
            energy_sum=0,
            peak_abs_component=0,
            clipped_complex_samples=0,
        ),
        dict(
            adc_bits=12,
            complex_samples=3,
            components=6,
            energy_sum=2048**2,
            peak_abs_component=2048,
            clipped_complex_samples=1,
        ),
    ]
    return dict(adc_bits=12, samples_per_rx=4, per_frame_statistics=rows)


def slot(target, control, accepted):
    def score(power):
        return {"sync": [sqrt(power), sqrt(power)], "accepted": accepted}

    return dict(
        target=score(target),
        controls={
            "wrong_lag": score(0.94),
            "time_342us": score(control),
            "time_620us": score(control),
        },
    )


def test_no_clock_preserves_adc_values_and_marks_sinr_unavailable():
    row = quality(receipt(), {"tracks": []})
    assert row["power_dbfs"] == pytest.approx(10 * log10(1 / 8))
    assert row["peak_dbfs"] == 0
    assert row["clipping_ppm"] == 250000 and row["clipped_samples"] == 1
    assert row["refill_power_dbfs"][0] is None
    assert row["preamble_sinr_proxy_db"] is None and row["paired_slots"] == 0
    json.dumps(row, allow_nan=False)


def test_sinr_uses_matched_controls_and_all_paired_targets_including_rejected_frames():
    unpaired = slot(0.9, 0.2, True)
    del unpaired["controls"]["time_620us"]
    measured = {
        "tracks": [
            {"slots": [slot(0.40, 0.05, True), slot(0.10, 0.05, False), unpaired]},
            {"slots": [slot(0.10, 0.05, False)]},
        ]
    }
    row = quality(receipt(), measured)
    assert row["paired_slots"] == 3
    assert row["tracks"][0]["paired_slots"] == 2
    assert row["target_projection_fraction"] == pytest.approx(0.2)
    assert row["preamble_control_contrast_db"] == pytest.approx(10 * log10(0.2 / 0.05))
    assert row["preamble_sinr_proxy_db"] == pytest.approx(10 * log10(0.15 / 0.8))


def test_no_excess_can_report_negative_contrast_without_a_finite_sinr():
    row = quality(receipt(), {"tracks": [{"slots": [slot(0.01, 0.02, False)]}]})
    assert row["preamble_control_contrast_db"] == pytest.approx(10 * log10(0.5))
    assert row["preamble_sinr_proxy_db"] is None
    assert row["paired_slots"] == 1


def test_inconsistent_verified_receipt_is_rejected():
    r = receipt()
    r["samples_per_rx"] -= 1
    with pytest.raises(ValueError, match="science refill geometry"):
        quality(r, {"tracks": []})


def test_periodic_prefix_resolves_in_each_quarter_despite_carrier_offset():
    rng = np.random.default_rng(20261129)
    useful = rng.integers(-100, 100, (4 * 160, 256, 2), dtype=np.int16)
    samples = np.concatenate((useful[:, -8:], useful), axis=1).reshape(-1, 2)
    result = cp_quality(samples)
    assert (result["positive_quarters"], result["tested_quarters"]) == (4, 4)
    assert min(result["quarter_margins_ppm"]) > 2000
    iq = samples[:, 0] + 1j * samples[:, 1]
    rotated = cp_quality(iq * np.exp(2j * np.pi * 300000 * np.arange(len(iq)) / 60000000))
    np.testing.assert_allclose(
        rotated["quarter_margins_ppm"], result["quarter_margins_ppm"], rtol=1e-4
    )


def test_prefix_noise_and_stationary_tone_controls_and_unsupported_geometry():
    rng = np.random.default_rng(471)
    samples = rng.integers(-100, 100, (4 * 80000, 2), dtype=np.int16)
    assert cp_quality(samples)["positive_quarters"] < 4
    # An unmodulated carrier has no periodic covariance after removing its steady component.
    assert cp_quality(np.full(4 * 30000, 128 + 64j))["positive_quarters"] == 0
    zero = cp_quality(np.zeros_like(samples))
    assert zero["tested_quarters"] == 0 and zero["quarter_margins_ppm"] == [None] * 4
    with pytest.raises(ValueError, match="60 MS/s"):
        cp_quality(samples, sample_rate_hz=15000000)
