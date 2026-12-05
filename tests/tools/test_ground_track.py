import hashlib
import json

import numpy as np
import pytest

from leo.sky.frames import geodetic_to_ecef_km
from tools import rooftop_fleet_context as fleet
from tools.rooftop_burst_replay import ground_track as ground

TEXT = (
    "0 STARLINK-30817\n"
    "1 58238U 23171J   26338.35596184  .00000455  00000-0  26058-4 0  9992\n"
    "2 58238  43.0058 202.5426 0001695 262.2490  97.8170 15.27578264170978\n"
)
MID = 1796431450659453101
EPOCH = 1796373155102976000
XY = [-2993120.514339331, -4480183.753052077]


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def archive(tmp_path):
    capture = b"{}"
    manifest = sha(capture)
    (tmp_path / "capture.json").write_bytes(capture)
    start, end = MID - 10**9, MID + 10**9
    bracket = dict(
        source_capture_sha256=manifest, before_arm_utc_ns=start, after_acquisition_close_utc_ns=end
    )
    (tmp_path / "host-utc-bracket.json").write_text(json.dumps(bracket))
    bounds = dict(
        status="available",
        method="causal-starlink-fleet-v1",
        frame="rotating ECEF",
        before_arm_utc_ns=start,
        evaluation_utc_ns=MID,
        collected_utc_ns=start - 10**9,
        catalog_sha256=sha(TEXT.encode()),
        propagated_spacecraft=12000,
        radius_floor_m=1,
        radius_limit_m=10**8,
        speed_floor_mps=1,
        speed_limit_mps=10000,
        radial_speed_limit_mps=5000,
    )
    context = fleet.bind(fleet.capture_request(tmp_path, manifest), bounds)
    site = json.loads(ground.donor_orbit.SITE.read_bytes())
    source = dict(
        view="full",
        samples=60_000_000,
        sample_rate_hz=60_000_000,
        duration_s=1.0,
        causal_fleet_context=context,
        causal_fleet_context_sha256=context["sha256"],
        serial=site["radio_serial"],
        manifest_sha256=manifest,
    )
    model = {
        a: dict(
            midpoint_m=XY[i] + 1, velocity_mps=4600.0, acceleration_mps2=0.1, quality_passes=True
        )
        for i, a in enumerate("XY")
    }
    identity = dict(
        id_word=None, id_bits=0, status="nominal_id_out_of_band_alternate_layouts_unevaluated"
    )
    clock = dict(
        clock=1,
        identity=identity,
        motion=dict(midpoint_s=0.5, axes=model, all_geometry_folds_feasible=True),
    )
    primary = dict(source=source, clocks=[clock])
    lo, hi, method = ground.second_orbit.midpoint_bracket({}, start, end)
    selected = dict(
        status="position_candidate",
        norad=58238,
        name="STARLINK-30817",
        spacecraft_number=30817,
        x_m=XY[0],
        y_m=XY[1],
        element_epoch_utc_ns=EPOCH,
        collected_utc_ns=bounds["collected_utc_ns"],
        catalog_sha256=bounds["catalog_sha256"],
        station_sha256=sha(ground.donor_orbit.SITE.read_bytes()),
        midpoint_utc_ns=MID,
        midpoint_bounds_utc_ns=[lo, hi],
        midpoint_method=method,
        nearest_xy_m=2**0.5,
        runner_up_xy_m=40_000,
        visible_candidates=10,
    )
    ledger = dict(
        schema="leo.rooftop-fullsamp04-motion/v1",
        recording=tmp_path.name,
        clock=1,
        folds=[[0, 2, 3, 1]] * 3,
        time_s=[0.1, 0.18, 0.6, 0.62],
        axes={
            a: dict(summary=v.copy(), fold_states=[[[v["midpoint_m"], 4600.0, 0.1]] * 4] * 3)
            for a, v in model.items()
        },
    )
    return primary, selected, ledger


def test_pinned_orbit_input_io_errors_trigger_retry_but_missing_capture_envelope_abstains(tmp_path):
    primary, _, _ = archive(tmp_path)
    primary["source"]["center_hz"] = 1342343750

    def offline(_bounds):
        raise RuntimeError("archived catalog is offline")

    row = ground.second_orbit.measure(tmp_path, primary, catalog_reader=offline)[1]
    assert row["reason_code"] == "orbital_input_unavailable" and "offline" in row["reason"]
    primary["source"]["causal_fleet_context"]["envelope"]["status"] = "unavailable"
    row = ground.second_orbit.measure(tmp_path, primary, catalog_reader=offline)[1]
    assert row["status"] == "unavailable" and "reason_code" not in row


def test_geodetic_and_conditional_altitude_projection_round_trip():
    cases = [
        (0, 0, 500_000),
        (35, -179.9, 521_000),
        (-53, 24, 490_000),
        (89.99, 55, 600_000),
        (-90, 0, 550_000),
    ]
    expected = np.array(cases)
    ecef = np.array([geodetic_to_ecef_km(*c) * 1000 for c in cases])
    actual = ground.geodetic(ecef)
    np.testing.assert_allclose(actual, expected, rtol=0, atol=1e-7)
    recovered = ground._xyz_on_shell(ecef[:, :2], expected[:, 2], expected[:, 0] >= 0)
    np.testing.assert_allclose(recovered, ecef, rtol=0, atol=1e-5)
    with pytest.raises(ValueError, match="intersect"):
        ground._xyz_on_shell(np.array([[1e7, 0]]), np.array([500_000]), np.array([True]))


def test_ground_track_reconstructs_real_epoch_and_conditional_xy(tmp_path, monkeypatch):
    primary, selected, ledger = archive(tmp_path)
    peer_calls = []

    def peer_comparison(**measurements):
        peer_calls.append(measurements)
        return dict(status="unavailable", reason="no matched historical sample in fixture")

    monkeypatch.setattr(ground.tle_agreement, "assess", peer_comparison)
    row = ground.build(
        tmp_path,
        primary,
        {1: selected},
        catalog_reader=lambda bounds: TEXT,
        motion_ledgers={1: ledger},
    )[1]
    assert row["status"] == "position_candidate"
    assert row["tle"]["line1"] == TEXT.splitlines()[1]
    assert row["tle"]["element_epoch_utc_ns"] == EPOCH
    assert row["tle"]["catalog_sha256"] == sha(TEXT.encode())
    assert row["tle"]["element_sha256"] == sha(TEXT.removeprefix("0 ").encode())
    assert row["tle_agreement"]["status"] == "unavailable"
    assert peer_calls == [
        dict(
            norad=58238,
            element_epoch_ns=EPOCH,
            midpoint_ns=MID,
            before_arm_ns=MID - 10**9,
            inclination_deg=pytest.approx(43.0058),
            altitude_m=row["science"]["altitude_m"][10],
            latitude_deg=row["science"]["latitude_deg"][10],
        )
    ]
    assert row["orbit"]["utc_ns"][180] == row["science"]["utc_ns"][10] == MID
    np.testing.assert_allclose(row["science"]["ecef_m"][10][:2], XY, rtol=0, atol=0.001)
    np.testing.assert_array_equal(row["orbit"]["ecef_m"][180], row["science"]["ecef_m"][10])
    assert row["science"]["utc_ns"][-1] - row["science"]["utc_ns"][0] == 10**9
    assert row["orbit"]["utc_ns"][-1] - row["orbit"]["utc_ns"][0] == pytest.approx(
        row["orbital_period_s"] * 1e9, abs=2
    )
    assert row["time_bounds"]["utc_ns"] == selected["midpoint_bounds_utc_ns"]
    bounds = row["science_time_bounds"]
    assert bounds["start_utc_ns"][0] <= row["science"]["utc_ns"][0] <= bounds["start_utc_ns"][1]
    assert (
        bounds["exclusive_end_utc_ns"][0]
        <= row["science"]["utc_ns"][-1]
        <= bounds["exclusive_end_utc_ns"][1]
    )
    assert row["identity"]["id_word"] is None
    rf = row["rf"]
    assert rf["status"] == "conditional_xy" and rf["fold_count"] == 12
    np.testing.assert_allclose(rf["science"]["altitude_m"], row["science"]["altitude_m"], atol=1e-6)
    np.testing.assert_array_equal(rf["science"]["ecef_m"][10][:2], np.asarray(XY) + 1)
    assert rf["observed_span_s"] == [0.1, 0.62]
    measured = row["rf_axes"]
    assert measured["axes"]["X"]["values_m"][1] == XY[0] + 1
    assert measured["axes"]["Y"]["values_m"][1] == XY[1] + 1
    assert row["station"]["altitude_m"] is None
    assert row["elevation"]["status"] == "unavailable"
    reference = row["elevation"]["reference_surface"]
    assert reference["height_m"] == 0.0
    assert reference["elapsed_s"] == pytest.approx(np.linspace(0, 1, 21))
    assert len(reference["tle_deg"]) == len(reference["rf_conditional_deg"]) == 21
    assert 0 < reference["tle_deg"][10] < 90
    assert reference["tle_deg"][10] == pytest.approx(reference["rf_conditional_deg"][10], abs=0.001)


def test_ground_elevation_relative_to_known_height_and_horizon():
    site = dict(
        latitude_deg=0.0,
        longitude_deg=0.0,
        altitude_m=123,
        altitude_datum="WGS84 ellipsoid",
        sha256="x",
        revision="test",
    )
    at = geodetic_to_ecef_km(0, 0, 123) * 1000
    science = dict(
        utc_ns=[1, 11, 21], ecef_m=(at + np.array([[50, 0, 0], [0, 50, 0], [-50, 50, 0]])).tolist()
    )
    el = ground._elevation(site, science, {})
    assert el["status"] == "available" and el["height_m"] == 123
    assert el["tle_deg"] == pytest.approx([90, 0, -45])
    assert "rf_conditional_deg" not in el and "reference_surface" not in el
    assert (
        ground._elevation({**site, "longitude_deg": None}, science, {})["status"] == "unavailable"
    )


def test_unassociated_clock_retains_only_passing_single_axis_without_querying_a_catalog(tmp_path):
    primary, _, _ = archive(tmp_path)
    motion = primary["clocks"][0]["motion"]
    motion["axes"]["Y"]["quality_passes"] = False
    row = ground.build(tmp_path, primary, {}, catalog_reader=lambda _: pytest.fail("no catalog"))[1]
    assert row["status"] == row["elevation"]["status"] == "unavailable"
    assert set(row["rf_axes"]["axes"]) == {"X"}
    assert row["rf_axes"]["axes"]["X"]["values_m"] == pytest.approx(
        [XY[0] + 1 - 2300 + 0.0125, XY[0] + 1, XY[0] + 1 + 2300 + 0.0125]
    )


@pytest.mark.parametrize(
    "changed,why",
    [
        ({"element_epoch_utc_ns": EPOCH + 1}, "unique TLE"),
        ({"element_epoch_utc_ns": MID}, "not pre-arm"),
        ({"status": "id_confirmed"}, "RF word"),
        ({"x_m": XY[0] + 2}, "reproduce"),
        ({"midpoint_utc_ns": MID + 1}, "UTC bounds"),
    ],
)
def test_inconsistent_association_provenance_abstains(tmp_path, changed, why):
    primary, selected, _ = archive(tmp_path)
    row = ground.build(
        tmp_path, primary, {1: {**selected, **changed}}, catalog_reader=lambda bounds: TEXT
    )[1]
    assert row["status"] == "unavailable" and why in row["reason"] and "science" not in row


def test_primary_can_show_catalog_alone_and_missing_reference_never_needs_archive(tmp_path):
    primary, selected, ledger = archive(tmp_path)
    primary["clocks"][0]["identity"].update(status="legacy_full", id_bits=16, id_word=30817)
    ledger["recording"] = "different"
    row = ground.build(
        tmp_path,
        primary,
        {1: {**selected, "status": "id_confirmed"}},
        catalog_reader=lambda _: TEXT,
        motion_ledgers={1: ledger},
    )[1]
    assert row["status"] == "id_confirmed" and row["rf"]["status"] == "unavailable"
    row = ground.build(tmp_path, primary, {1: selected}, catalog_reader=lambda _: TEXT + " ")[1]
    assert row["status"] == "unavailable" and "digest" in row["reason"]
    row = ground.build(
        tmp_path, primary, {}, catalog_reader=lambda _: pytest.fail("no catalog read")
    )[1]
    assert row["status"] == "unavailable" and "science" not in row
