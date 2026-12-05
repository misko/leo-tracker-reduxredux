"""Propagate the exact causal orbital record selected for a one-second RF clock."""

import hashlib
import json
from pathlib import Path

import numpy as np

from leo.sky.frames import WGS84_ECCENTRICITY_SQUARED as E2
from leo.sky.frames import (
    WGS84_SEMI_MAJOR_AXIS_KM,
    ecef_to_enu_matrix,
    geodetic_to_ecef_km,
    greenwich_mean_sidereal_time_rad,
    julian_day_from_utc_ns,
    look_angles,
    teme_to_ecef,
)
from leo.sky.propagation import parse_element_set_records, parse_element_sets, propagate_grid
from leo.sky.sampling import SamplingGrid
from tools import rooftop_fleet_context as fleet
from tools.rooftop_burst_replay import donor_orbit, orbit_feasibility, second_orbit, tle_agreement

SCHEMA = "leo.rooftop-ground-track-clock/v1"
A_M = 1_000 * WGS84_SEMI_MAJOR_AXIS_KM
SECOND_NS = 1_000_000_000
USABLE = ("id_confirmed", "position_candidate")


def geodetic(ecef_m):
    """WGS84 geodetic latitude, longitude (degrees) and ellipsoid height (metres)."""
    xyz = np.asarray(ecef_m, dtype=float)
    if xyz.ndim != 2 or xyz.shape[1] != 3 or not np.isfinite(xyz).all():
        raise ValueError("invalid ECEF positions")
    x, y, z = xyz.T
    rho = np.hypot(x, y)
    if np.any(np.hypot(rho, z) < 1):
        raise ValueError("geodetic point is indeterminate at the origin")
    phi = np.arctan2(z, rho * (1 - E2))
    for _ in range(8):
        normal = A_M / np.sqrt(1 - E2 * np.sin(phi) ** 2)
        phi = np.arctan2(z + E2 * normal * np.sin(phi), rho)
    height = rho * np.cos(phi) + z * np.sin(phi) - A_M * np.sqrt(1 - E2 * np.sin(phi) ** 2)
    return np.column_stack((np.degrees(phi), np.degrees(np.arctan2(y, x)), height))


def _positions(xyz):
    lat, lon, height = geodetic(xyz).T
    return dict(
        latitude_deg=lat.tolist(),
        longitude_deg=lon.tolist(),
        altitude_m=height.tolist(),
        ecef_m=xyz.tolist(),
    )


def _xyz_on_shell(xy, height, north):
    """Complete an RF X/Y fit using an explicit geodetic-height and hemisphere assumption."""
    rho = np.hypot(*xy.T)
    if np.any(rho > A_M + height) or not np.isfinite(xy).all():
        raise ValueError("RF X/Y do not intersect the selected WGS84 altitude shell")
    lo, hi = np.zeros(len(xy)), np.full(len(xy), np.pi / 2)
    for _ in range(48):
        phi = (lo + hi) / 2
        normal = A_M / np.sqrt(1 - E2 * np.sin(phi) ** 2)
        below = (normal + height) * np.cos(phi) > rho
        lo, hi = np.where(below, phi, lo), np.where(below, hi, phi)
    phi = (lo + hi) / 2
    normal = A_M / np.sqrt(1 - E2 * np.sin(phi) ** 2)
    z = (normal * (1 - E2) + height) * np.sin(phi)
    return np.column_stack((xy, np.where(north, z, -z)))


def _rf_axes(clock):
    """Read the held RF fits directly from this clock's primary motion summary."""
    motion = clock.get("motion") or {}
    axes = {}
    if motion.get("all_geometry_folds_feasible") and motion.get("midpoint_s") == 0.5:
        for name in "XY":
            axis = motion.get("axes", {}).get(name, {})
            if axis.get("quality_passes") is not True:
                continue
            state = [axis.get(k) for k in ("midpoint_m", "velocity_mps", "acceleration_mps2")]
            if not all(isinstance(v, (int, float)) and np.isfinite(v) for v in state):
                continue
            x, v, a = state
            axes[name] = dict(
                values_m=[x - 0.5 * v + 0.125 * a, x, x + 0.5 * v + 0.125 * a],
                midpoint_velocity_mps=v,
                acceleration_mps2=a,
            )
    return dict(
        status="available" if axes else "unavailable",
        axes=axes,
        elapsed_s=[0.0, 0.5, 1.0],
        source="fullsamp.json clock.motion; held RF axis gates and causal fleet geometry prior",
        frame="rotating ECEF",
    )


def _elevation(station, science, rf):
    lat, lon, height = (station.get(k) for k in ("latitude_deg", "longitude_deg", "altitude_m"))
    if not all(isinstance(v, (int, float)) and np.isfinite(v) for v in (lat, lon)):
        return dict(status="unavailable", reason="Verified station coordinates unavailable")
    if abs(lat) > 90 or abs(lon) > 180:
        return dict(status="unavailable", reason="Invalid station coordinates")
    datum = str(station.get("altitude_datum") or "").casefold().replace("-", " ").replace("_", " ")
    actual = (
        isinstance(height, (int, float))
        and np.isfinite(height)
        and datum in {"wgs84", "wgs84 ellipsoid", "wgs84 ellipsoidal", "wgs 84 ellipsoid"}
    )
    observer = geodetic_to_ecef_km(lat, lon, height if actual else 0)
    rotation = ecef_to_enu_matrix(lat, lon)

    def angles(track):
        xyz = np.asarray(track["ecef_m"]) / 1000
        return look_angles(xyz, np.zeros_like(xyz), observer, rotation)[1].tolist()

    utc = np.asarray(science["utc_ns"], dtype=np.int64)
    result = dict(
        status="available",
        elapsed_s=((utc - utc[0]) / SECOND_NS).tolist(),
        tle_deg=angles(science),
        height_m=float(height) if actual else 0.0,
        height_datum="WGS84 ellipsoid",
        station_revision=station["revision"],
        station_sha256=station["sha256"],
        method="Geometric elevation in the observer's local east-north-up frame; no refraction",
    )
    if rf.get("status") == "conditional_xy" and rf["science"]["utc_ns"] == science["utc_ns"]:
        result["rf_conditional_deg"] = angles(rf["science"])
    if actual:
        return result
    return dict(
        status="unavailable",
        reason="Station ellipsoid height unavailable. A zero-height reference is provided.",
        reference_surface=result,
    )


def _rf(clock, ledger, science, recording):
    try:
        motion = clock["motion"]
        if not motion["all_geometry_folds_feasible"] or not all(
            motion["axes"][axis]["quality_passes"] for axis in "XY"
        ):
            raise ValueError("both rotating-ECEF X/Y fits must pass their RF gates")
        if not ledger or ledger.get("schema") != "leo.rooftop-fullsamp04-motion/v1":
            raise ValueError("verified full-interval fold-state ledger unavailable")
        if ledger["recording"] != recording or ledger["clock"] != clock["clock"]:
            raise ValueError("fold ledger belongs to another recording or clock")
        coefficients = []
        fold_positions = []
        for a in "XY":
            axis = ledger["axes"][a]
            keys = ("midpoint_m", "velocity_mps", "acceleration_mps2")
            values = [axis["summary"][k] for k in keys]
            if not axis["summary"]["quality_passes"] or values != [
                motion["axes"][a][k] for k in keys
            ]:
                raise ValueError("held motion summary differs from primary")
            states = np.asarray(axis["fold_states"], dtype=float)
            if (
                states.shape != (3, 4, 3)
                or not np.isfinite(states).all()
                or not np.isfinite(values).all()
            ):
                raise ValueError(
                    "expected twelve matched finite position, velocity and acceleration fits"
                )
            coefficients.append(values)
            fold_positions.append(states[:, :, 0].reshape(-1))
        t = np.asarray(science["utc_ns"], dtype=np.int64)
        mid = len(t) // 2
        dt = (t - t[mid]) / SECOND_NS
        times = np.asarray(ledger["time_s"], dtype=float)
        folds = np.asarray(ledger["folds"])
        if (
            not len(times)
            or not np.isfinite(times).all()
            or np.any(np.diff(times) <= 0)
            or not 0 <= times[0] <= times[-1] < 1
            or motion["midpoint_s"] != 0.5
            or folds.shape != (3, len(times))
            or any(set(r) != set(range(4)) for r in folds)
        ):
            raise ValueError("motion epochs or random fold labels do not match the one-second fit")
        xy = np.column_stack((np.ones(len(t)), dt, dt**2 / 2)) @ np.asarray(coefficients).T
        height = np.asarray(science["altitude_m"])
        north = np.asarray(science["latitude_deg"]) >= 0
        model = _positions(_xyz_on_shell(xy, height, north))
        folds_xy = np.column_stack(fold_positions)
        folds = _positions(_xyz_on_shell(folds_xy, height[mid], north[mid]))
        return dict(
            status="conditional_xy",
            method="held_rf_xy_on_tle_geodetic_altitude_and_hemisphere",
            interpretation=(
                "RF-fitted X/Y use the orbital reference for ellipsoid altitude and Z hemisphere. "
                "Fold dispersion is descriptive and its coverage probability is unknown."
            ),
            observed_span_s=[float(times[0]), float(times[-1])],
            science=dict(utc_ns=science["utc_ns"], **model),
            midpoint_folds=folds,
            fold_order="random split 0..2, fold 0..3 within split",
            fold_count=12,
        )
    except (KeyError, TypeError, ValueError) as exc:
        return dict(status="unavailable", reason=str(exc))


def _context(recording, source, catalog_reader):
    if source["view"] != "full" or source["samples"] != source["sample_rate_hz"]:
        raise ValueError("expected the verified full one-second source")
    if source["duration_s"] != 1.0 or source["sample_rate_hz"] != 60_000_000:
        raise ValueError("expected sixty million science samples")
    context = source["causal_fleet_context"]
    captured = (recording / "capture.json").read_bytes()
    if hashlib.sha256(captured).hexdigest() != source["manifest_sha256"]:
        raise ValueError("capture manifest changed")
    request = fleet.capture_request(recording, source["manifest_sha256"])
    validated = fleet.validate(context, request)
    bounds = validated["envelope"]
    if (
        validated["sha256"] != source["causal_fleet_context_sha256"]
        or bounds["status"] != "available"
    ):
        raise ValueError("verified causal fleet context unavailable")
    start, end = request["before_arm_utc_ns"], request["after_acquisition_close_utc_ns"]
    lo, hi, method = second_orbit.midpoint_bracket(json.loads(captured), start, end)
    if end - start < SECOND_NS or not start < lo <= hi < end:
        raise ValueError("invalid bounds for science midpoint")
    raw = catalog_reader(bounds)
    if hashlib.sha256(raw.encode("ascii")).hexdigest() != bounds["catalog_sha256"]:
        raise ValueError("catalog content differs from the pre-arm digest")
    site_raw = donor_orbit.SITE.read_bytes()
    site = json.loads(site_raw)
    if (
        source["serial"] != site["radio_serial"]
        or not site["valid_from_utc_ns"] <= start < end <= site["valid_until_utc_ns"]
    ):
        raise ValueError("station authority does not cover this observation")
    station = {
        k: site.get(k)
        for k in (
            "station_id",
            "revision",
            "latitude_deg",
            "longitude_deg",
            "altitude_m",
            "altitude_datum",
            "position_evidence",
        )
    }
    station["sha256"] = hashlib.sha256(site_raw).hexdigest()
    return parse_element_set_records(raw), bounds, station, (start, end, lo, hi, method)


def _element(records, selection, bounds):
    epoch = selection["element_epoch_utc_ns"]
    if not 0 < bounds["before_arm_utc_ns"] - epoch <= orbit_feasibility.MAX_AGE_NS:
        raise ValueError("selected element epoch is stale or not pre-arm")
    matches = {}
    for r in records:
        if r.satellite_number == selection["norad"] and r.name == selection["name"]:
            cat = parse_element_sets(r.text)
            if cat.element_epoch_utc_ns()[0] == epoch:
                matches[(r.first_line, r.second_line)] = (r, cat)
    if len(matches) != 1:
        raise ValueError("exact name, NORAD, and epoch did not identify a unique TLE")
    record, cat = next(iter(matches.values()))
    return cat, dict(
        provider="space-track",
        name=record.name,
        line1=record.first_line,
        line2=record.second_line,
        element_epoch_utc_ns=epoch,
        catalog_sha256=bounds["catalog_sha256"],
        collected_utc_ns=bounds["collected_utc_ns"],
        element_sha256=hashlib.sha256(record.text.encode("ascii")).hexdigest(),
        digest_format="canonical name, line1, line2 with LF after each",
    )


def _track(cat, times):
    # The grid propagator accepts at least three knots. Insert a midpoint between two boundaries.
    knots = np.asarray(times, dtype=np.int64)
    calculation = (
        knots
        if len(knots) >= 3
        else np.array([knots[0], (int(knots[0]) + int(knots[-1])) // 2, knots[-1]])
    )
    grid = SamplingGrid(
        tuple(map(int, calculation)),
        len(calculation) // 2,
        max(1e-9, float(calculation[-1] - calculation[0]) / (len(calculation) - 1) / SECOND_NS),
    )
    states = propagate_grid(cat, grid)
    if not states.usable[0]:
        raise ValueError("SGP4 failed at a ground-track epoch")
    gmst = greenwich_mean_sidereal_time_rad(*julian_day_from_utc_ns(calculation))
    xyz, _ = teme_to_ecef(states.position_teme_km[0], states.velocity_teme_km_s[0], gmst)
    xyz = xyz * 1000
    if len(knots) == 2:
        xyz = xyz[[0, -1]]
    return dict(utc_ns=knots.tolist(), **_positions(xyz))


def _add_tracks(row, clock, selection, context, ledger):
    records, bounds, station, (start, end, lo, hi, method) = context
    mid = (lo + hi) // 2
    if (
        selection["catalog_sha256"] != bounds["catalog_sha256"]
        or selection["collected_utc_ns"] != bounds["collected_utc_ns"]
        or selection["station_sha256"] != station["sha256"]
        or list(selection["midpoint_bounds_utc_ns"]) != [lo, hi]
        or selection["midpoint_utc_ns"] != mid
        or selection["midpoint_method"] != method
    ):
        raise ValueError("selected orbit, station or UTC bounds differ from the capture evidence")
    cat, tle = _element(records, selection, bounds)
    mean_motion = cat.satellites[0].no_kozai
    if not np.isfinite(mean_motion) or mean_motion <= 0:
        raise ValueError("TLE mean motion is invalid")
    period = 2 * np.pi * 60 / mean_motion
    orbit = _track(
        cat, mid + np.rint(np.linspace(-period / 2, period / 2, 361) * SECOND_NS).astype(np.int64)
    )
    science = _track(cat, mid + np.arange(-10, 11, dtype=np.int64) * 50_000_000)
    predicted_xy = np.asarray(science["ecef_m"][10][:2])
    if not np.allclose(predicted_xy, [selection["x_m"], selection["y_m"]], atol=1e-3, rtol=0):
        raise ValueError("propagated midpoint does not reproduce the selected orbit")
    id_source = clock.get("identity", {})
    if selection["status"] == "id_confirmed" and (
        id_source.get("conflict")
        or id_source.get("id_bits") != 16
        or id_source.get("status") not in ("legacy", "legacy_full")
        or id_source.get("id_word") != selection["spacecraft_number"] % 65536
    ):
        raise ValueError("independent full RF word does not support the orbital association")
    if selection["status"] == "position_candidate":
        axes = clock["motion"]["axes"]
        if (
            id_source.get("conflict")
            or id_source.get("id_word") is not None
            or not clock["motion"]["all_geometry_folds_feasible"]
            or not all(axes[a]["quality_passes"] for a in "XY")
        ):
            raise ValueError("coordinate association lacks its original RF gates")
        xy = np.array([axes[a]["midpoint_m"] for a in "XY"])
        distance = np.linalg.norm(xy - predicted_xy)
        if not np.isclose(distance, selection["nearest_xy_m"], rtol=0, atol=1e-3):
            raise ValueError("candidate separation does not match the selected clock")
    # Nominal 60 MS/s with the same conservative 1,000 ppm allowance used by midpoint_bracket.
    half_min, half_max = 499_500_000, 500_500_000
    begin = [max(start, lo - half_max), min(hi - half_min, end - 2 * half_min)]
    finish = [max(lo + half_min, start + 2 * half_min), min(end, hi + half_max)]
    reference = {
        k: selection[k]
        for k in (
            "nearest_xy_m",
            "runner_up_xy_m",
            "visible_candidates",
            "elevation_deg",
            "min_elevation_deg",
            "spacecraft_number",
        )
        if k in selection
    }
    reference["method"] = (
        "independent 16-bit RF word and unique visible catalog alias"
        if selection["status"] == "id_confirmed"
        else "nearest isolated visible catalog candidate from the RF-fitted X/Y position"
    )
    reference["selected_using_rf_xy"] = selection["status"] == "position_candidate"
    rf = _rf(clock, ledger, science, row["recording"])
    row.update(
        status=selection["status"],
        name=selection["name"],
        norad=selection["norad"],
        tle=tle,
        tle_agreement=tle_agreement.assess(
            norad=selection["norad"],
            element_epoch_ns=tle["element_epoch_utc_ns"],
            midpoint_ns=mid,
            before_arm_ns=start,
            inclination_deg=float(np.degrees(cat.satellites[0].inclo)),
            altitude_m=science["altitude_m"][10],
            latitude_deg=science["latitude_deg"][10],
        ),
        station=station,
        association=reference,
        orbit=orbit,
        science=science,
        orbital_period_s=period,
        midpoint_utc_ns=mid,
        midpoint_bounds_utc_ns=[lo, hi],
        midpoint_method=method,
        time_bounds=_track(cat, [lo, hi]),
        science_time_bounds=dict(
            start_utc_ns=begin,
            exclusive_end_utc_ns=finish,
            outer_track=_track(cat, [begin[0], finish[1]]),
        ),
        reference_frame=(
            "SGP4 TEME to rotating ECEF using GMST with UTC approximating UT1 and polar motion "
            "omitted. Latitude, longitude and ellipsoid altitude use WGS84."
        ),
        orbit_interval="one TLE mean-motion period centered on nominal science midpoint",
        rf=rf,
        elevation=_elevation(station, science, rf),
    )


def build(recording, primary, orbit_rows, *, catalog_reader, motion_ledgers=None):
    """Return one orbital association or abstention per clock on verified read-only inputs."""
    recording = Path(recording)
    result = {}
    needed = []
    for clock in primary["clocks"]:
        n = clock["clock"]
        match = orbit_rows.get(n, {})
        ident = clock.get("identity", {})
        row = dict(
            schema=SCHEMA,
            recording=recording.name,
            clock=n,
            source_capture_sha256=primary["source"]["manifest_sha256"],
            status="unavailable",
            identity={
                k: ident.get(k) for k in ("id_word", "id_bits", "id_mask", "status", "conflict")
            },
            rf=dict(status="unavailable", reason="no selected orbital altitude and hemisphere"),
            rf_axes=_rf_axes(clock),
            elevation=dict(
                status="unavailable",
                reason="No verified complete RF XYZ position or selected orbit",
            ),
        )
        result[n] = row
        if match.get("status") in USABLE:
            needed.append((row, clock, match))
        else:
            row["reason"] = match.get("reason") or "no accepted causal orbital association"
    if not needed:
        return result
    try:
        context = _context(recording, primary["source"], catalog_reader)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
        for row, _, _ in needed:
            row["reason"] = str(exc)
        return result
    for row, clock, match in needed:
        try:
            _add_tracks(row, clock, match, context, (motion_ledgers or {}).get(clock["clock"]))
        except (OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            row["reason"] = str(exc)
    return result
