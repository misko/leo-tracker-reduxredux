import numpy as np
import pytest
from PIL import Image

from tools.rooftop_burst_replay import ground_track_maps as maps
from tools.rooftop_burst_replay.ground_map_geography import LocalMap, classify


@pytest.mark.parametrize("lon,lat", [(0, 0), (179.995, 0), (-179.99, 78), (90, 90), (55, -90)])
def test_local_wgs84_square_stays_metric_across_seams(lon, lat):
    frame = LocalMap(lon, lat)
    e, n = np.meshgrid([-2.5, 0, 2.5], [-2.5, 0, 2.5])
    x, y = frame.inverse(e, n)
    np.testing.assert_allclose(frame.project(x, y), np.stack((e, n), axis=-1), atol=1e-9)
    assert np.isnan(frame.project(lon + 180, -lat)).all()


def test_global_seam_and_offline_land_lake_ocean():
    x, y = maps.map_line([179.0, -179.0, -175.0], [10.0, 12.0, 13.0])
    np.testing.assert_allclose(x, [179, 180, np.nan, -180, -179, -175], equal_nan=True)
    np.testing.assert_allclose(y, [10, 11, np.nan, 11, 12, 13], equal_nan=True)
    np.testing.assert_array_equal(
        classify([0, -119, -87.2, 179.99, 0], [0, 37, 44.2, 0, -89]), [0, 1, 2, 0, 1]
    )


def test_full_fold_envelope_precedes_viewport_and_handles_degenerate_fits():
    pts = np.array([[-4.0, -4.0], [4.0, -4.0], [0.0, 4.0], [0.0, 0.0]])
    kind, hull, span = maps.fold_envelope(pts)
    assert kind == "area" and len(hull) == 3
    assert np.all(np.max(np.abs(hull), axis=1) > 2.5)
    np.testing.assert_equal(span, [8, 8])
    assert maps.fold_envelope(np.ones((12, 2)))[0] == "point"
    assert maps.fold_envelope(np.stack((np.arange(12), np.arange(12)), axis=1))[0] == "line"
    assert maps.fold_envelope(np.array([[np.nan, 0.0]]))[0] == "unavailable"


def sample():
    clock = np.uint64(1700000000000000000).item()
    utc = (clock + np.arange(-10, 11, dtype=np.int64) * 50_000_000).tolist()
    science = dict(
        utc_ns=utc, latitude_deg=np.zeros(21), longitude_deg=np.linspace(179.94, 180.02, 21)
    )
    full = {
        "utc_ns": [clock - 10**12, clock, clock + 10**12],
        "latitude_deg": [-10, 0, 10],
        "longitude_deg": [130, 179.99, -130],
    }
    rf = dict(
        status="conditional_xy",
        science={**science, "latitude_deg": np.ones(21) * 0.06},
        midpoint_folds=dict(
            latitude_deg=[0.06, 0.0601, 0.0599], longitude_deg=[179.979, 179.981, 179.981]
        ),
    )
    return dict(
        clock=1,
        name="TEST",
        norad=12345,
        status="position_candidate",
        midpoint_utc_ns=clock,
        midpoint_bounds_utc_ns=[utc[8], utc[12]],
        tle=dict(element_epoch_utc_ns=clock - 10**12, collected_utc_ns=clock - 10**11),
        orbit=full,
        science=science,
        time_bounds=full,
        rf=rf,
    )


def test_figure_contains_complete_tracks_in_padded_square(tmp_path):
    s = sample()
    fig = maps.local_map(s, "example")
    ax, side = fig.axes[:2]
    frame = LocalMap(*maps.midpoint(s["science"], s["midpoint_utc_ns"]))
    points = np.vstack(
        [frame.project(*maps.coordinates(track)) for track in (s["science"], s["rf"]["science"])]
    )
    extent = np.array([ax.get_xlim(), ax.get_ylim()])
    spread = np.max(np.ptp(points, axis=0))
    np.testing.assert_allclose(np.ptp(extent, axis=1), 1.36 * spread)
    assert np.all(points.min(axis=0) - extent[:, 0] >= spread * 0.1799)
    assert np.all(extent[:, 1] - points.max(axis=0) >= spread * 0.1799)
    assert ax.get_xlabel().startswith("East")
    assert any("candidate" in t.get_text() for t in fig.texts)
    labels = "\n".join(t.get_text() for t in side.texts)
    assert "outside window" not in labels
    assert "uncalibrated" in labels and "Fold span" in labels
    assert any("Observed midpoint-fit area" in t.get_text() for t in side.get_legend().get_texts())
    assert np.all(ax.images[0].get_array() == 0)
    assert maps.render(tmp_path, "sample", {"status": "unavailable"}) == {}
    assert not list(tmp_path.iterdir())
    artifacts = maps.render(tmp_path, "sample", s)
    for k, name in artifacts.items():
        with Image.open(tmp_path / name) as img:
            assert k in img.info["Title"] and "Natural Earth" in img.info["Description"]
            img.verify()


def test_tle_only_fixed_span_minimum_and_verified_elevation():
    s = sample()
    s["science"]["latitude_deg"] = np.zeros(21)
    s["science"]["longitude_deg"] = np.ones(21) * 180
    s["rf"] = dict(status="unavailable")
    s["elevation"] = dict(status="available", elapsed_s=[0, 0.5, 1], tle_deg=[10, 11, 12])
    fig = maps.local_map(s, "example")
    np.testing.assert_allclose(np.ptp(fig.axes[0].get_xlim()), 1)
    ax = next(a for a in fig.axes if a.get_title(loc="left") == "Elevation during capture")
    assert [line.get_label() for line in ax.lines] == ["Causal TLE"]
    assert any("recorded height" in t.get_text() for t in fig.texts)


def test_elevation_distinguishes_actual_station_and_reference_height():
    s = sample()
    s["elevation"] = dict(
        status="unavailable",
        reason="Unknown station height",
        reference_surface=dict(
            status="available",
            elapsed_s=[0, 0.5, 1],
            tle_deg=[30.0, 30.2, 30.4],
            rf_conditional_deg=[31.0, 31.2, 31.4],
            height_m=0,
        ),
    )
    fig = maps.local_map(s, "example")
    ax = next(a for a in fig.axes if a.get_title(loc="left") == "Elevation during capture")
    assert [line.get_label() for line in ax.lines] == ["Causal TLE", "RF X/Y + TLE-derived Z"]
    np.testing.assert_array_equal(ax.lines[1].get_xdata(), [0, 0.5, 1])
    np.testing.assert_array_equal(ax.lines[1].get_ydata(), [31.0, 31.2, 31.4])
    assert any("Roof height unknown" in t.get_text() for t in fig.texts)


def test_historical_tle_discrepancy_and_rf_fit_envelopes_are_distinct():
    row = sample()
    row["status"] = "id_confirmed"
    row["tle_agreement"] = dict(status="available", radius_m=800, peer_n=25)
    row["time_bounds"] = dict(longitude_deg=[179.977, 179.981], latitude_deg=[0.0, 0.0])
    row["science_time_bounds"] = dict(
        outer_track=dict(longitude_deg=[179.92, -179.96], latitude_deg=[0.0, 0.0])
    )
    fig = maps.local_map(row, "example")
    main, side = fig.axes[:2]
    exposure, midpoint, rf = main.patches
    assert np.ptp(exposure.get_xy()[:, 0]) > 14
    assert 1.6 < np.ptp(midpoint.get_xy()[:, 0]) < 2.1
    assert np.ptp(rf.get_xy()[:, 0]) < 1
    context = next(ax for ax in fig.axes if "geographic context" in ax.get_title(loc="left"))
    assert len(context.patches) == 2
    assert np.max(np.abs(context.patches[0].get_xy())) < context.get_xlim()[1]
    assert any("Historical TLE P95" in t.get_text() for t in side.get_legend().get_texts())
    assert any(ax.get_title(loc="left") == "RF midpoint fits" for ax in fig.axes)
    assert any("ID-linked" in t.get_text() for t in fig.texts)
