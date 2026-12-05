"""Compare a one-second RF clock with causal orbital geometry in rotating ECEF."""

import hashlib
import json
import math
import re

import numpy as np

from leo.contracts.starlink_frequency import STARLINK_LNB_LO_HZ
from leo.sky.frames import (
    ecef_to_enu_matrix,
    geodetic_to_ecef_km,
    greenwich_mean_sidereal_time_rad,
    julian_day_from_utc_ns,
    look_angles,
    teme_to_ecef,
)
from leo.sky.propagation import parse_element_sets, propagate_grid
from leo.sky.sampling import SamplingGrid
from tools.rooftop_burst_replay import donor_orbit, orbit_feasibility

HALF_SECOND = 500_000_000
LIGHT_SPEED = 299_792_458.0


def midpoint_bracket(capture, start, end):
    """Bound the science midpoint by the earliest possible arm and latest complete refill.

    A monotonic return is taken after all samples of that refill exist. Both clock
    pairs surround the same acquisition. Allow 1,000 ppm on each elapsed interval.
    """
    ppm = 0.001
    # Nominal rate error also affects the duration of half the science interval.
    half_min, half_max = int(HALF_SECOND * (1 - ppm)), math.ceil(HALF_SECOND * (1 + ppm))
    fallback = (start + half_min, end - half_min, "host_arm_close")
    arm = capture.get("arm_monotonic_ns")
    close = capture.get("buffer_closed_monotonic_ns")
    arrivals = [r.get("returned_monotonic_ns") for r in capture.get("frames", [])]
    if (
        not isinstance(arm, int)
        or not isinstance(close, int)
        or close <= arm
        or len(arrivals) != 41
        or not all(isinstance(v, int) for v in arrivals)
        or not arm < arrivals[0] <= arrivals[-1] < close
        or any(a > b for a, b in zip(arrivals[:-1], arrivals[1:], strict=True))
        or abs((end - start) - (close - arm)) > (close - arm) * ppm
    ):
        return fallback
    last_possible_first_sample = min(
        end - math.floor(((close - returned) + (i + 1) * 25_000_000) * (1 - ppm))
        for i, returned in enumerate(arrivals)
    )
    upper = min(fallback[1], last_possible_first_sample + half_max)
    if upper < fallback[0] or upper == fallback[1]:
        return fallback
    return fallback[0], upper, "verified_refill_return_bound"


def reference_states(raw, start, end, site, sky_hz, *, midpoint_bounds=None):
    catalog = parse_element_sets(raw)
    epochs = catalog.element_epoch_utc_ns()
    latest, aliases = {}, {}
    for i, (name, norad) in enumerate(zip(catalog.names, catalog.satellite_numbers, strict=True)):
        match = re.fullmatch(r"STARLINK[- ](\d+)", name.strip(), re.I)
        if match:
            word = int(match[1])
            aliases.setdefault(word & 32767, set()).add(norad)
            if 0 < start - epochs[i] <= orbit_feasibility.MAX_AGE_NS and (
                norad not in latest or epochs[i] > epochs[latest[norad]]
            ):
                latest[norad] = i
    indices = list(latest.values())
    earliest, latest_mid = midpoint_bounds or (start + HALF_SECOND, end - HALF_SECOND)
    mid = (earliest + latest_mid) // 2
    times = (
        start,
        earliest,
        mid - HALF_SECOND,
        mid,
        mid + HALF_SECOND,
        latest_mid,
        end,
    )
    state = propagate_grid(catalog, SamplingGrid(times, 3, 0.5), indices)
    gmst = greenwich_mean_sidereal_time_rad(*julian_day_from_utc_ns(times))
    pos, vel = teme_to_ecef(state.position_teme_km, state.velocity_teme_km_s, gmst)
    observer = geodetic_to_ecef_km(
        site["latitude_deg"], site["longitude_deg"], site["altitude_m"] or 0.0
    )
    rotation = ecef_to_enu_matrix(site["latitude_deg"], site["longitude_deg"])
    _, elevation, _, rate = look_angles(pos, vel, observer, rotation)
    good = state.usable & np.isfinite(rate).all(axis=1) & np.isfinite(elevation).all(axis=1)
    if int(good.sum()) < orbit_feasibility.MIN_FRESH_FRACTION * len(
        {n for group in aliases.values() for n in group}
    ):
        raise ValueError("insufficient fresh propagated fleet coverage")
    valid = {catalog.satellite_numbers[indices[i]] for i in np.flatnonzero(good)}
    rows = []
    for row in np.flatnonzero(good & (elevation.max(axis=1) >= 0)):
        i = indices[row]
        rows.append(
            dict(
                name=catalog.names[i],
                norad=catalog.satellite_numbers[i],
                spacecraft_number=int(re.search(r"\d+$", catalog.names[i].strip())[0]),
                element_epoch_utc_ns=int(epochs[i]),
                min_elevation_deg=float(elevation[row].min()),
                elevation_deg=float(elevation[row, 3]),
                x_m=float(pos[row, 3, 0] * 1000),
                y_m=float(pos[row, 3, 1] * 1000),
                vx_mps=float(vel[row, 3, 0] * 1000),
                vy_mps=float(vel[row, 3, 1] * 1000),
                range_rate_mps=float(rate[row, 3] * 1000),
                range_accel_mps2=float((rate[row, 4] - rate[row, 2]) * 1000),
                drift_khz_s=float(-sky_hz * (rate[row, 4] - rate[row, 2]) / LIGHT_SPEED),
                range_rate_time_excursion_mps=float(
                    np.max(np.abs(rate[row, [1, 5]] - rate[row, 3])) * 1000
                ),
                xy_time_excursion_m=float(
                    np.linalg.norm(pos[row, [1, 5], :2] - pos[row, 3, :2], axis=1).max() * 1000
                ),
            )
        )
    return rows, {suffix for suffix, nors in aliases.items() if not nors <= valid}


def select(clock, rows, incomplete_aliases):
    identity = clock["identity"]
    if identity.get("conflict"):
        return dict(status="unavailable", reason="conflicting RF identity evidence")
    word = identity.get("id_word")
    if word is not None:
        matches = [r for r in rows if r["spacecraft_number"] & 32767 == word & 32767]
        # Only an unaided RF record qualifies for an independent ID comparison.
        if (
            identity["id_bits"] == 16
            and identity["status"] in ("legacy", "legacy_full")
            and word & 32767 not in incomplete_aliases
            and len(matches) == 1
            and matches[0]["spacecraft_number"] % 65536 == word
            and matches[0]["min_elevation_deg"] > 0
        ):
            return dict(status="id_confirmed", **matches[0])
        return dict(
            status="unavailable", reason="full word lacks a unique independently confirmed orbit"
        )
    axes = clock.get("motion", {}).get("axes", {})
    if not clock.get("motion", {}).get("all_geometry_folds_feasible") or not all(
        axes.get(a, {}).get("quality_passes") and axes[a].get("midpoint_m") is not None
        for a in "XY"
    ):
        return dict(status="unavailable", reason="both coordinate fits must pass their RF gates")
    x, y = (axes[a]["midpoint_m"] for a in "XY")
    candidates = sorted(
        ((math.hypot(x - r["x_m"], y - r["y_m"]), r) for r in rows if r["elevation_deg"] > 0),
        key=lambda pair: (pair[0], pair[1]["norad"]),
    )
    if len(candidates) < 2:
        return dict(status="unavailable", reason="too few midpoint-visible catalog objects")
    distance, first = candidates[0]
    runner = candidates[1][0]
    nearer_bound = min(d - r["xy_time_excursion_m"] for d, r in candidates[1:])
    ok = (
        distance <= 10_000
        and runner > 25_000
        and first["min_elevation_deg"] > 0
        and distance + first["xy_time_excursion_m"] < nearer_bound
    )
    evidence = dict(
        nearest_xy_m=distance, runner_up_xy_m=runner, visible_candidates=len(candidates)
    )
    if not ok:
        return dict(
            status="unavailable", reason="position did not isolate a catalog candidate", **evidence
        )
    return dict(status="position_candidate", **first, **evidence)


def measure(recording, primary, *, catalog_reader):
    clocks, source = primary["clocks"], primary["source"]
    result = {}
    if not clocks:
        return {}
    try:
        context = source["causal_fleet_context"]
        bounds, request = context["envelope"], context["request"]
        if bounds["status"] != "available":
            raise ValueError("capture has no verified fleet envelope")
        bracket_data = (recording / "host-utc-bracket.json").read_bytes()
        bracket = json.loads(bracket_data)
        start, end = bracket["before_arm_utc_ns"], bracket["after_acquisition_close_utc_ns"]
        site_bytes = donor_orbit.SITE.read_bytes()
        site = json.loads(site_bytes)
        if (
            end - start < 2 * HALF_SECOND
            or bounds["evaluation_utc_ns"] != (start + end) // 2
            or bounds["before_arm_utc_ns"] != start
            or request["after_acquisition_close_utc_ns"] != end
            or request["utc_bracket_sha256"] != hashlib.sha256(bracket_data).hexdigest()
            or bracket["source_capture_sha256"] != source["manifest_sha256"]
            or source["serial"] != site["radio_serial"]
            or not site["valid_from_utc_ns"] <= start < end <= site["valid_until_utc_ns"]
        ):
            raise ValueError("station, time bracket or fleet receipt does not match capture")
        sky_hz = source["center_hz"] + STARLINK_LNB_LO_HZ
        capture_data = (recording / "capture.json").read_bytes()
        if hashlib.sha256(capture_data).hexdigest() != source["manifest_sha256"]:
            raise ValueError("host refill times belong to a different capture")
        earliest, latest, epoch_method = midpoint_bracket(json.loads(capture_data), start, end)
        try:
            raw = catalog_reader(bounds)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            raise OSError(
                f"could not read the catalog named in the capture receipt: {exc}"
            ) from exc
        rows, missing = reference_states(
            raw, start, end, site, sky_hz, midpoint_bounds=(earliest, latest)
        )
        accelerations = np.array([r["range_accel_mps2"] for r in rows if r["elevation_deg"] > 0])
        if not len(accelerations):
            raise ValueError("no propagated midpoint-visible spacecraft")
        counts, bins = np.histogram(accelerations, bins=32)
        provenance = dict(
            catalog_sha256=bounds["catalog_sha256"],
            collected_utc_ns=bounds["collected_utc_ns"],
            midpoint_utc_ns=(earliest + latest) // 2,
            midpoint_time_uncertainty_s=(latest - earliest) / 2e9,
            midpoint_method=epoch_method,
            midpoint_bounds_utc_ns=[earliest, latest],
            archived_arm_close_midpoint_utc_ns=(start + end) // 2,
            sky_frequency_hz=sky_hz,
            station_sha256=hashlib.sha256(site_bytes).hexdigest(),
            fleet_range_accel_histogram=dict(
                edges_mps2=bins.tolist(),
                counts=counts.tolist(),
                visible=len(accelerations),
                min_mps2=float(accelerations.min()),
                max_mps2=float(accelerations.max()),
            ),
        )
        for c in clocks:
            selection = select(c, rows, missing)
            if selection["status"] == "position_candidate":
                seen = c.get("accepted_eighth_sample_counters", [])
                if not seen or not min(seen) <= 8 * source["midpoint_sequence"] <= max(seen):
                    selection = dict(
                        status="unavailable",
                        reason="no measured frame span across the position epoch",
                    )
            result[c["clock"]] = dict(**selection, **provenance)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        for c in clocks:
            result[c["clock"]] = dict(
                status="unavailable", reason=f"causal orbital reference unavailable: {exc}"
            )
            if isinstance(exc, OSError):
                result[c["clock"]]["reason_code"] = "orbital_input_unavailable"
    return result
