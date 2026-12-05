from copy import deepcopy

import pytest

from leo.contracts.starlink_frequency import STARLINK_LNB_LO_HZ
from tools.rooftop_burst_replay import los_metrics as los
from tools.rooftop_burst_replay import los_timing_calibration as cal

START = cal.LATEST_TRAINING_BOUND_NS + 100_000_000_000


def observation(
    name,
    seconds,
    norad=91,
    orbit_rate=10.0,
    received=100.0,
    prefix=108.0,
    timing=92.0,
    tuning="xyz",
    center=1_342_343_748,
):
    # Set apparent velocities directly, then convert to native Hz and delay slopes.
    sky = center + STARLINK_LNB_LO_HZ
    epoch = START + int(seconds * 1e9)
    fields = {}
    for key, v in (("preamble_khz", received), ("prefix_khz", prefix)):
        if v is None:
            continue
        fields[key] = dict(
            status="measured",
            measured=50,
            held=49,
            span_s=[0.1, 0.9],
            orders={"linear": dict(coefficients=[-v * sky / los.C / 1000, 0], midpoint_slope=1)},
        )
    fields["delay_ns"] = dict(
        status="measured",
        measured=45,
        held=42,
        span_s=[0.1, 0.9],
        orders={
            "quadratic": dict(
                midpoint_slope=-timing / los.C * 1e9, midpoint_curvature=-8 / los.C * 1e9
            )
        },
    )
    o = dict(
        status="position_candidate",
        norad=norad,
        name="STARLINK-TEST",
        sky_frequency_hz=sky,
        midpoint_utc_ns=epoch,
        midpoint_bounds_utc_ns=[epoch - 300_000_000, epoch + 300_000_000],
        midpoint_time_uncertainty_s=0.3,
        station_sha256=cal.STATION_SHA256,
        catalog_sha256="orbit",
        element_epoch_utc_ns=12,
        range_rate_mps=orbit_rate,
        range_accel_mps2=7,
    )
    capture = dict(
        serial=cal.SERIAL,
        channel=2,
        duration_s=1.0,
        sample_rate_hz=60_000_000,
        tuning=tuning,
        center_hz=center,
        manifest_sha256=name,
        midpoint_utc_ns=epoch,
        time_uncertainty_s=0.3,
    )
    return (
        dict(
            schema="leo.rooftop-second-velocity-diagnostics/v1",
            channel=2,
            source_capture_sha256=name,
            recording=name,
            clocks=[dict(clock=1, orbit=o, fields=fields)],
        ),
        capture,
    )


def test_different_tunings_use_actual_sky_frequency_and_three_signed_differences():
    a = observation("group-01", 0, orbit_rate=10)
    b = observation(
        "group-03",
        7,
        orbit_rate=110,
        received=205,
        prefix=220,
        timing=187,
        tuning="xyz_direct",
        center=1_341_810_376,
    )
    result = los.build(*b, previous=[a])
    row = result["clocks"][0]
    change = row["change"]
    assert result["schema"] == los.SCHEMA and result["algorithm_name"] == "FULLSAMP05"
    assert change["method"] == "median_of_three"
    assert change["interval_s"] == pytest.approx(7)
    assert [
        change[k + "_mps"]
        for k in ("preamble", "cyclic_prefix", "frame_stretch", "consensus", "tle", "spread")
    ] == pytest.approx([105, 112, 95, 105, 100, 17])
    assert change["consensus_minus_tle_mps"] == pytest.approx(5)
    assert row["measurements"]["frame_stretch"]["apparent_mps"] == pytest.approx(-187)
    assert row["acceleration"]["frame_stretch_mps2"] == pytest.approx(8)
    assert row["acceleration"]["frame_stretch_minus_tle_mps2"] == pytest.approx(1)


def test_rejects_midpoint_extrapolation_preserves_missing_values_and_uses_preamble_fallback():
    a = observation("group-01", 0)
    b = observation("group-02", 5)
    b[0]["clocks"][0]["fields"]["prefix_khz"]["span_s"] = [0.7, 0.95]
    r = los.build(*b, previous=[a])["clocks"][0]
    assert r["measurements"]["cyclic_prefix"]["reason"] == "midpoint_outside_measured_span"
    assert r["change"]["cyclic_prefix_mps"] is None
    assert r["change"]["preamble_mps"] == 0
    assert r["change"]["method"] == "preamble_fallback"
    assert r["absolute"]["tle_mps"] == 10 and r["absolute"]["preamble_mps"] is None
    assert r["absolute"]["reason"] == "no_recent_carrier_donor"


def test_recent_other_spacecraft_provides_orbit_aided_bias_in_hertz():
    donor = observation("earlier-01", -300, norad=11, orbit_rate=30, received=100, prefix=110)
    a = observation(
        "current-03",
        5,
        orbit_rate=250,
        received=290,
        prefix=310,
        tuning="xyz_direct_49_68",
        center=1_341_810_376,
    )
    latest_same = observation("earlier2-01", -40, norad=91, received=5000)
    same_triplet = observation("current-01", 0, norad=121, received=5000)
    future = observation("next-01", 10, norad=121, received=5000)
    r = los.build(*a, previous=[donor, latest_same, same_triplet, future])["clocks"][0]
    absolute = r["absolute"]
    f0 = donor[1]["center_hz"] + STARLINK_LNB_LO_HZ
    f1 = a[1]["center_hz"] + STARLINK_LNB_LO_HZ
    target = [290 - 70 * f0 / f1, 310 - 80 * f0 / f1, 92 + cal.bias_mps(91)]
    assert absolute["donor_recording"] == "earlier-01"
    assert absolute["donor_age_s"] == pytest.approx(305)
    assert [absolute[k + "_mps"] for k in los.METHODS] == pytest.approx(target)
    assert absolute["consensus_mps"] == pytest.approx(sorted(target)[1])
    assert absolute["timing_training_sha256"] == cal.TRAINING_CLOCKS_SHA256
    assert r["change"]["consensus_mps"] is None


@pytest.mark.parametrize(
    "case",
    [
        "other_channel",
        "other_radio",
        "other_station",
        "future",
        "old",
        "overlap",
        "repeated_raw_capture",
    ],
)
def test_incompatible_history_is_ineligible(case):
    a = observation("prior-01", 0)
    b = observation("current-03", 5)
    if case == "other_channel":
        a[0]["channel"] = a[1]["channel"] = 3
    if case == "other_radio":
        a[1]["serial"] = "other"
    if case == "other_station":
        a[0]["clocks"][0]["orbit"]["station_sha256"] = "other"
    if case == "future":
        a = observation("future-01", 6)
    if case == "old":
        a = observation("prior-01", -11)
    if case == "overlap":
        a = observation("prior-01", 4.6)
    if case == "repeated_raw_capture":
        a[0]["source_capture_sha256"] = a[1]["manifest_sha256"] = b[1]["manifest_sha256"]
    r = los.build(*b, previous=[a])["clocks"][0]
    assert r["change"]["reason"] == "no_prior_match_within_15s"
    assert r["change"]["consensus_mps"] is None


def test_timing_training_is_past_only_station_scoped_and_excludes_target_satellite():
    chosen = next(iter(cal.OFFSETS_MPS))
    a = observation("group-01", 0, norad=chosen)
    expected = los.median([v for n, v in cal.OFFSETS_MPS.items() if n != chosen])
    assert los.build(*a)["clocks"][0]["absolute"]["frame_stretch_bias_mps"] == expected
    bad = observation("group-01", -200, norad=chosen)
    assert los.build(*bad)["clocks"][0]["absolute"]["frame_stretch_mps"] is None
    a[0]["clocks"][0]["orbit"]["station_sha256"] = "other"
    assert los.build(*a)["clocks"][0]["absolute"]["frame_stretch_mps"] is None


def test_no_clock_no_assoc_and_ambiguous_clock_handling():
    a = observation("group-01", 0)
    b = observation("group-02", 5)
    blank = deepcopy(a[0])
    blank["clocks"] = []
    x = los.build(blank, a[1])
    assert x["status"] == "no_clock" and x["clocks"] == [] and x["midpoint_utc_ns"] == START
    missing = deepcopy(b[0])
    missing["clocks"][0]["orbit"] = {"status": "unavailable", "reason": "ambiguous position"}
    r = los.build(missing, b[1], previous=[a])["clocks"][0]
    assert (
        r["association"] == "unavailable" and r["change"]["reason"] == "missing_position_candidate"
    )
    assert r["absolute"]["frame_stretch_mps"] is None and r["acceleration"][
        "frame_stretch_mps2"
    ] == pytest.approx(8)
    duplicate = dict(a[0]["clocks"][0], clock=2)
    a[0]["clocks"].append(duplicate)
    assert (
        los.build(*b, previous=[a])["clocks"][0]["change"]["reason"] == "ambiguous_clock_assignment"
    )


def test_different_catalog_and_independent_id_keep_rf_values():
    a = observation("group-01", 0)
    b = observation("group-02", 5, received=101)
    b[0]["clocks"][0]["orbit"].update(catalog_sha256="new", status="id_confirmed")
    r = los.build(*b, previous=[a])["clocks"][0]
    assert r["association"] == "id_confirmed"
    assert r["change"]["preamble_mps"] == pytest.approx(1) and r["change"]["tle_mps"] is None
    b[1]["manifest_sha256"] = "wrong"
    with pytest.raises(ValueError, match="Incompatible"):
        los.build(*b)


def test_missing_utc_drops_orbit_calibration_but_preserves_local_acceleration():
    d, s = observation("group-01", 0)
    for k in ("midpoint_utc_ns", "midpoint_bounds_utc_ns"):
        d["clocks"][0]["orbit"].pop(k)
    result = los.build(d, s)["clocks"][0]
    assert result["association_reason"] == "unverified_orbit_epoch"
    assert result["absolute"]["tle_mps"] is None
    assert result["acceleration"]["frame_stretch_mps2"] == pytest.approx(8)
    assert result["acceleration"]["tle_mps2"] is None


def test_invalid_time_bounds_clock_roster_and_duplicate_calibrator():
    a = observation("old-01", -8, norad=11)
    b = observation("now-01", 0)
    dup = deepcopy(a[0]["clocks"][0])
    a[0]["clocks"].append(dup)
    with pytest.raises(ValueError, match="roster"):
        los.validate_source(*a)
    dup["clock"] = 2
    assert los.build(*b, previous=[a])["clocks"][0]["absolute"]["donor_recording"] is None
    b[1].update(midpoint_bounds_utc_ns=[START - 1, START + 1])
    with pytest.raises(ValueError, match="differs from verified"):
        los.validate_source(*b)
    b[0]["clocks"][0]["orbit"]["midpoint_bounds_utc_ns"] = [START + 1, START + 2]
    with pytest.raises(ValueError, match="Invalid LOS midpoint"):
        los.validate_source(*b)


def test_disagreement_counts_common_frames_only_with_signed_median_and_abs_percentile():
    d, s = observation("example-01", 0)
    c = d["clocks"][0]
    c["slots"] = [{"prefix_khz": 1.0}, {"preamble_khz": -1.0}]
    assert los.build(d, s)["clocks"][0]["carrier_agreement"] == dict(
        common_frames=0, median_delta_hz=None, p90_abs_delta_hz=None
    )
    c["slots"].append(dict(prefix_khz=10, preamble_khz=12))
    assert los.build(d, s)["clocks"][0]["carrier_agreement"] == dict(
        common_frames=1, median_delta_hz=-2000.0, p90_abs_delta_hz=2000.0
    )
    c["slots"].extend([dict(prefix_khz=11, preamble_khz=10), dict(prefix_khz=11, preamble_khz=11)])
    assert los.build(d, s)["clocks"][0]["carrier_agreement"] == dict(
        common_frames=3, median_delta_hz=0.0, p90_abs_delta_hz=1800.0
    )
