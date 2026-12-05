"""Scientific rendering uses the published units, sign and observed time support."""

from copy import deepcopy

import pytest
from PIL import Image

from tools.rooftop_burst_replay import los_plots


def _inputs():
    native = dict(
        clock=1,
        slots=[
            dict(time_s=0.25, preamble_khz=2.0, prefix_khz=3.5, delay_ns=130.0),
            dict(time_s=0.75, preamble_khz=4.0, delay_ns=131.0),
        ],
        fields={
            "preamble_khz": dict(
                span_s=[0.25, 0.75], orders=dict(linear=dict(coefficients=[3, 2]))
            ),
            "prefix_khz": dict(orders={}),
            "delay_ns": dict(
                orders=dict(quadratic=dict(coefficients=[100, 2, 120], midpoint_curvature=960))
            ),
        },
    )
    m = dict(
        clock=1,
        association="position_candidate",
        name="Test spacecraft",
        measurements=dict(
            preamble=dict(samples=2), cyclic_prefix=dict(samples=1), frame_stretch=dict(samples=2)
        ),
        absolute=dict(reason="no_recent_calibration"),
        acceleration=dict(
            preamble_mps2=0.0, frame_stretch_mps2=-4.0, tle_mps2=-3.0, spread_mps2=4.0
        ),
        change=dict(
            status="available",
            method="preamble_fallback",
            previous_recording="earlier",
            previous_clock=2,
            interval_s=7.1,
            preamble_mps=-10.0,
            consensus_mps=-10.0,
            tle_mps=-11.0,
            spread_mps=None,
            reason="missing_cyclic_prefix_midpoint",
        ),
    )
    other_native = deepcopy(native)
    other_native.update(clock=2, slots=[], fields={k: dict(orders={}) for k in native["fields"]})
    other = deepcopy(m)
    other.update(
        clock=2,
        name=None,
        association="unavailable",
        measurements={k: dict(samples=0) for k in m["measurements"]},
        change=dict(reason="no_previous_match"),
        acceleration={},
    )
    return (
        dict(recording="test-1s", channel=2, clocks=[native, other_native]),
        dict(clocks=[m, other]),
    )


@pytest.mark.parametrize("empty", [False, True])
def test_four_distinct_valid_pngs_including_unavailable_clock(tmp_path, empty):
    report, metrics = _inputs()
    if empty:
        report["clocks"] = []
        metrics["clocks"] = []
    los_plots.render(tmp_path, report, metrics)
    paths = sorted(tmp_path.glob("*.png"))
    assert {p.name for p in paths} == {
        "los-carrier.png",
        "los-acceleration.png",
        "los-velocity-change.png",
        "los-disagreement.png",
    }
    assert len({p.read_bytes() for p in paths}) == 4
    for p in paths:
        with Image.open(p) as im:
            assert "test-1s" in im.info["Title"]
            assert im.width >= 1000
            im.verify()


def test_time_support_signs_availability_and_frame_matched_difference():
    report, metrics = _inputs()

    def axes(panel):
        return los_plots._figure(report, metrics, "Test", panel, "").axes

    carrier, absolute, *_ = axes(los_plots._carrier)
    assert list(carrier.lines[0].get_xdata()) == [0.25, 0.75]
    assert list(carrier.collections[0].get_offsets()[:, 1]) == [2, 4]
    assert "no recent calibration" in absolute.texts[0].get_text()
    timing, acceleration, *_ = axes(los_plots._acceleration)
    assert [p[1] for p in timing.collections[0].get_offsets()] == [31, 30]
    assert [float(x.get_xdata()[0]) for x in acceleration.lines] == [0, -4, -3]
    assert "m/s²" in acceleration.get_xlabel()
    pair, values, missing, _ = axes(los_plots._change)
    assert "earlier" in pair.texts[0].get_text() and "preamble fallback" in pair.texts[0].get_text()
    assert [float(x.get_xdata()[0]) for x in values.lines] == [-10, -10, -11]
    assert "no previous match" in missing.texts[0].get_text()
    delta, counts, no_delta, _ = axes(los_plots._disagreement)
    assert delta.collections[0].get_offsets().tolist() == [[0.25, 1.5]]
    assert "Common frames    1" in counts.texts[0].get_text()
    assert "No frames with both" in no_delta.texts[0].get_text()
