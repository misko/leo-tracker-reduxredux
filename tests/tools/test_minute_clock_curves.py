"""The dashboard measures raw received offsets and labels unobserved clocks explicitly."""

import numpy as np
import pytest

from tools.rooftop_burst_replay import minute_clock_curves as curves

SOURCE = dict(
    path="/station/example",
    sample_rate_hz=60_000_000,
    duration_s=1.0,
    channel=2,
    center_hz=1_342_343_748,
)


def signal():
    slots = []
    for k in range(20, 620, 20):
        t = k / 750
        delay_us = 1000 + 4 * t - 0.3 * t * t
        sample = k * 80_000 + delay_us * 60
        slots.append(
            dict(
                slot=k,
                seed=dict(sample_index=sample, cfo_hz=100_000 - 2000 * t),
                predicted_sample=sample,
                target={"cfo_hz": 100_000 - 2000 * t},
            )
        )
    return dict(
        slots=slots,
        full_window_fit=dict(
            status="fitted",
            reference_time_s=0.5,
            cfo_hz=99_000,
            slope_hz_s=-2000,
            period_samples=80_000.32,
            origin_samples=60_000,
        ),
    )


def test_readout_units_quadratic_instantaneous_stretch_and_carrier_sign():
    track = signal()
    obs = curves.clock_observations(track, SOURCE)
    # derivative at t=0 is +4 ppm, with derivative slope -0.6 ppm/s
    quad = obs["quadratic"]
    _, slope, curve = quad["coefficients"]
    assert slope - 2 * curve * quad["reference_s"] == pytest.approx(4)
    assert 2 * curve == pytest.approx(-0.6)
    fig = curves._figure(dict(tracks=[track]), SOURCE, "carrier")
    measured = fig.axes[0].collections[0].get_offsets()
    assert measured[0, 1] == pytest.approx(100 - 2 * 20 / 750)
    assert fig.axes[0].get_ylabel() == "Received CFO (kHz)"
    t, delta = fig.axes[1].lines[0].get_data()
    assert np.diff(delta) / np.diff(t) == pytest.approx([-2])
    assert "oscillator offsets" in fig.get_supxlabel()
    _, shift_khz = fig.axes[2].lines[0].get_data()
    first_ppm = 4 - 0.6 * 20 / 750
    assert shift_khz[0] == pytest.approx(-11_092_343.748 * first_ppm / (1e6 + first_ppm))
    assert shift_khz[-1] > shift_khz[0] and shift_khz.max() < 0


def test_weak_and_missing_clocks_render_both_outputs(tmp_path):
    weak = signal()
    weak["slots"] = weak["slots"][:2]
    weak["full_window_fit"] = {"status": "insufficient training seeds"}
    assert curves.clock_observations(weak, SOURCE)["quadratic"] is None
    for ledger in (dict(tracks=[], seed_count=3), dict(tracks=[weak])):
        assert curves.render_clock_curves(ledger, SOURCE, tmp_path) == {
            "carrier": "carrier-doppler.png",
            "stretch": "frame-stretch.png",
        }
        for name in curves.FILES.values():
            assert (tmp_path / name).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    empty = curves._figure(dict(tracks=[], seed_count=3), SOURCE, "stretch")
    assert "3 blind preamble candidates" in empty.axes[0].texts[1].get_text()


def test_carrier_panel_shows_distinct_measurements_and_excludes_extrapolation():
    track = signal()
    for i, row in enumerate(track["slots"]):
        row["fold"] = i % 4
    track["slots"].insert(
        0, dict(slot=-1, fold=0, seed=None, predicted_sample=0, target={"cfo_hz": 70_000})
    )
    fine = [dict(clock=1, slots=[dict(time_s=0.12, preamble_khz=102, prefix_khz=101.562)])]
    fig = curves._figure(dict(tracks=[track]), SOURCE, "carrier", fine)
    coarse, local, prefix = fig.axes[0].collections
    assert "10 kHz" in coarse.get_label() and "2 kHz" in local.get_label()
    assert local.get_offsets()[0, 1] == 102
    assert prefix.get_offsets()[0, 1] == pytest.approx(101.562)
    assert np.min(fig.axes[1].collections[0].get_offsets()[:, 0]) > 0
