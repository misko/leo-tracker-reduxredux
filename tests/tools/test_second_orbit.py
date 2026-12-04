from types import SimpleNamespace

import pytest

from tools import rooftop_fleet_context as fleet
from tools.rooftop_burst_replay import second_orbit as orbit


def clock(identity=None):
    return dict(
        identity=identity or dict(id_word=None),
        motion=dict(
            all_geometry_folds_feasible=True,
            axes={a: dict(quality_passes=True, midpoint_m=0.0) for a in "XY"},
        ),
    )


def candidate(norad, x):
    return dict(
        norad=norad,
        spacecraft_number=norad,
        x_m=x,
        y_m=0.0,
        min_elevation_deg=8.0,
        elevation_deg=12.0,
        xy_time_excursion_m=9400.0,
    )


def test_position_candidate_requires_isolation_through_host_time_bracket():
    a, b = candidate(30, 8000.0), candidate(31, 40000.0)
    assert orbit.select(clock(), [a, b], set())["status"] == "position_candidate"
    assert orbit.select(clock(), [a, dict(b, x_m=26_000.0)], set())["status"] == "unavailable"
    assert orbit.select(clock(), [dict(a, x_m=11_000.0), b], set())["status"] == "unavailable"
    c = clock()
    c["motion"]["all_geometry_folds_feasible"] = False
    assert orbit.select(c, [a, b], set())["status"] == "unavailable"


def test_id_requires_complete_independent_rf_and_unique_low15_alias():
    identity = dict(id_word=30, status="legacy_full", id_bits=16, conflict=False)
    a, b = candidate(30, 15_000.0), candidate(32798, 100_000.0)
    assert orbit.select(clock(identity), [a], set())["status"] == "id_confirmed"
    assert orbit.select(clock(identity), [a, b], set())["status"] == "unavailable"
    assert orbit.select(clock(identity), [a], {30})["status"] == "unavailable"
    assert orbit.select(clock(dict(identity, conflict=True)), [a], set())["status"] == "unavailable"
    assert (
        orbit.select(clock(dict(identity, status="supplemental_full")), [a], set())["status"]
        == "unavailable"
    )


def test_catalog_reader_rejects_changed_pinned_reference():
    ref = SimpleNamespace(collected_utc_ns=100, sha256="pinned")
    reader = SimpleNamespace(select_latest_before=lambda *_: ref, read=lambda _: b"receipt")
    bounds = dict(before_arm_utc_ns=101, collected_utc_ns=100, catalog_sha256="pinned")
    assert fleet.read_pinned_catalog(bounds, reader) == b"receipt"
    with pytest.raises(ValueError, match="pre-arm catalog"):
        fleet.read_pinned_catalog(dict(bounds, catalog_sha256="changed"), reader)


def test_refill_epoch_is_an_upper_bound_including_transport_and_clock_margin():
    duration = 3_600_000_000
    capture = dict(
        arm_monotonic_ns=10_000_000,
        buffer_closed_monotonic_ns=10_000_000 + duration,
        frames=[dict(returned_monotonic_ns=610_000_000 + i * 70_000_000) for i in range(41)],
    )
    start = 1_796_000_000_000_000_000
    earliest, latest, method = orbit.midpoint_bracket(capture, start, start + duration + 3500)
    assert method == "verified_refill_return_bound"
    assert earliest <= start + 500_000_000
    assert start + 1_075_000_000 <= latest < start + 1_085_000_000
    assert (
        orbit.midpoint_bracket(capture, start, start + duration + 100_000_000)[2]
        == "host_arm_close"
    )
    assert orbit.midpoint_bracket({}, start, start + duration)[2] == "host_arm_close"
