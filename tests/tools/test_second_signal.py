"""Native preamble/OFDM signs, whole-frame model tests and public one-second figures."""

import json

import numpy as np
import pytest

from tools.rooftop_burst_replay import frame_prefix, second_signal, second_signal_plots


def _observations():
    times = np.arange(750) / 750 + 0.0002
    folds = np.random.default_rng(20261203).permutation(np.arange(750) % 4)
    return [
        dict(
            slot=i,
            fold=int(fold),
            time_s=float(t),
            delay_ns=1000 + t * 80 - 25 * t**2,
            prefix_khz=-198 + t * -3.5,
            preamble_khz=-197 + t * -3.5,
        )
        for i, (t, fold) in enumerate(zip(times, folds, strict=True))
    ]


def test_held_order_and_midpoint_slope_with_sparse_observations():
    rows = [r for r in _observations() if r["slot"] % 17 != 0]
    delay = second_signal.compare_orders(rows, "delay_ns")
    assert len(rows) - 10 < delay["held"] < len(rows)
    assert delay["orders"]["linear"]["held_mae"] > 1
    assert delay["orders"]["quadratic"]["held_mae"] < 1e-9
    assert delay["orders"]["quadratic"]["midpoint_slope"] == pytest.approx(55)
    assert delay["orders"]["quadratic"]["slope_95"] == pytest.approx([55, 55])
    assert delay["orders"]["quadratic"]["curvature_95"] == pytest.approx([-50, -50])
    carrier = second_signal.compare_orders(rows, "prefix_khz")
    assert carrier["orders"]["linear"]["midpoint_slope"] == pytest.approx(-3.5)
    late = second_signal.compare_orders(rows[-90:], "delay_ns")
    assert late["orders"]["linear"]["midpoint_slope"] is None
    assert late["orders"]["linear"]["slope_95"] is None
    assert second_signal.compare_orders(rows[:3], "delay_ns")["status"] == "insufficient_anchors"


def test_visibility_withholds_every_anchor_in_frames_own_fold():
    rows = _observations()
    middle = 200
    own = {r["slot"] for r in rows if r["fold"] == rows[middle]["fold"]}
    assert second_signal.visibility(rows, own)[middle] == second_signal.UNSEEN
    other_anchors = set(range(middle - 10, middle + 11)) - own
    state = second_signal.visibility(rows, other_anchors)
    assert state[middle] == second_signal.VISIBLE and state[500] == second_signal.UNSEEN


def test_prefix_frequency_and_decoy_lag():
    rng = np.random.default_rng(771)
    iq = (rng.normal(size=80000) + 1j * rng.normal(size=80000)).astype("c8")
    indices = 100 + frame_prefix.SYMBOLS[:, None] * frame_prefix.SLOT + frame_prefix.OFFSETS
    # Include an alias period to test that the preamble-selected branch is retained.
    actual_hz = -197_000
    phase = np.exp(2j * np.pi * actual_hz * frame_prefix.FFT / frame_prefix.RATE)
    iq[indices + frame_prefix.FFT] = iq[indices] * phase
    reference_hz = -195_000
    scores = frame_prefix.measure(iq, 100, reference_hz, 0)
    assert second_signal.prefix_pass(scores)
    assert reference_hz + scores["residual_hz"] == pytest.approx(actual_hz, abs=1000)
    assert not second_signal.prefix_pass(
        frame_prefix.measure(iq, 100, reference_hz, 0, lag=frame_prefix.FFT + 64)
    )


def test_no_clock_renders_public_pngs_without_reading_iq(tmp_path):
    source = dict(path="/station/example", sample_rate_hz=60_000_000, duration_s=1.0, channel=2)
    report = second_signal.publish(tmp_path, source, dict(tracks=[], seed_count=7), [], None, {})
    assert json.loads((tmp_path / "velocity-diagnostics.json").read_text()) == report
    fig = second_signal_plots._visibility(report)
    assert "7 blind preamble candidates" in fig.axes[0].texts[1].get_text()
    for name in ("models-and-orbit.png", "signal-visibility.png", "curvature-vs-fleet.png"):
        assert (tmp_path / name).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_measured_clock_and_unavailable_orbit_do_not_draw_reference(monkeypatch, tmp_path):
    rows = _observations()
    for r in rows:
        r.update(
            published_pass=True, target_score=0.8, control_score=0.2, overlaps_other_clock=False
        )
    monkeypatch.setattr(second_signal, "_measure", lambda *args: [rows])
    source = dict(path="/station/example", sample_rate_hz=60_000_000, duration_s=1.0, channel=2)
    report = second_signal.publish(tmp_path, source, dict(tracks=[{}]), [{"clock": 1}], None, {})
    fig = second_signal_plots._models(report)
    assert len(fig.axes) == 6
    assert "causal orbit association" in fig.subfigs[0]._suptitle.get_text()
    assert "Orbital prediction" not in fig.axes[4].get_legend_handles_labels()[1]
    assert all(val.get("prefix_wrong_lag_pass") is None for val in report["clocks"][0]["slots"])

    clock = report["clocks"][0]
    clock["orbit"] = dict(
        status="position_candidate",
        name="Synthetic candidate",
        norad=123,
        drift_khz_s=-3.1,
        vx_mps=6000,
        vy_mps=-2000,
        fleet_range_accel_histogram=dict(
            edges_mps2=[0, 20, 40], counts=[3, 5], visible=8, min_mps2=3, max_mps2=39
        ),
    )
    orbital = second_signal_plots._models(report)
    assert "Position-selected candidate" in orbital.subfigs[0]._suptitle.get_text()
    assert "Orbital prediction" in orbital.axes[4].get_legend_handles_labels()[1]
    curvature = second_signal_plots._curvature(report)
    assert "8 visible causal TLE predictions" in curvature.axes[0].get_title(loc="left")
    assert curvature.axes[1].lines[0].get_xdata()[0] == pytest.approx(-50 * 0.299792458)
