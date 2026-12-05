"""Line-of-sight diagnostics from archived RF fits and strictly earlier sightings.

Positive range rate means increasing rooftop-to-spacecraft distance. Frequencies
refer to received sky RF, with the nominal LNB translation restored. The
absolute estimator is an orbit-aided calibration on position-selected clocks.
"""

from math import isfinite
from statistics import median, quantiles

from leo.contracts.starlink_frequency import STARLINK_LNB_LO_HZ

from . import los_timing_calibration as calibration

C = 299_792_458.0
SCHEMA = "leo.rooftop-los-metrics/v1"
METHODS = ("preamble", "cyclic_prefix", "frame_stretch")
TUNINGS = {"xyz", "xyz_direct", "xyz_direct_49_68"}


def _finite(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and isfinite(value)


def _measurement(clock, sensor, sky_hz):
    timing = sensor == "frame_stretch"
    field = {
        "preamble": "preamble_khz",
        "cyclic_prefix": "prefix_khz",
        "frame_stretch": "delay_ns",
    }[sensor]
    src = clock.get("fields", {}).get(field, {})
    kind = "quadratic" if timing else "linear"
    fit = src.get("orders", {}).get(kind, {})
    span = src.get("span_s")
    row = dict(
        status="unavailable",
        reason=src.get("status", "missing_field"),
        order=kind,
        samples=src.get("measured", 0),
        held_samples=src.get("held", 0),
        span_s=span,
        cfo_hz=None,
        apparent_mps=None,
        acceleration_mps2=None,
        empirical_mps=None,
    )
    if not fit:
        if row["reason"] == "measured":
            row["reason"] = "missing_fit"
        return row
    if not span or len(span) != 2 or not span[0] <= 0.5 <= span[1]:
        return dict(row, reason="midpoint_outside_measured_span")
    slope = fit.get("midpoint_slope")
    if not _finite(slope):
        return dict(row, reason="missing_midpoint_slope")
    if timing:
        rate = slope * C * 1e-9
        curvature = fit.get("midpoint_curvature")
        return dict(
            row,
            status="available",
            reason=None,
            apparent_mps=rate,
            empirical_mps=-rate,
            acceleration_mps2=-curvature * C * 1e-9 if _finite(curvature) else None,
        )
    coefficients = fit.get("coefficients")
    if not coefficients or not _finite(coefficients[0]):
        return dict(row, reason="missing_midpoint_frequency")
    cfo_hz = coefficients[0] * 1000.0
    return dict(
        row,
        status="available",
        reason=None,
        cfo_hz=cfo_hz,
        apparent_mps=-C * cfo_hz / sky_hz,
        acceleration_mps2=-C * 1000.0 * slope / sky_hz,
    )


def _section(values, unit, reference=None):
    available = [x for x in values if x is not None]
    if len(available) == 3:
        consensus, method = median(available), "median_of_three"
    elif values[0] is not None:
        consensus, method = values[0], "preamble_fallback"
    else:
        consensus, method = None, "unavailable"
    estimates = {f"{s}_{unit}": val for s, val in zip(METHODS, values, strict=True)}
    differences = {
        f"{s}_minus_tle_{unit}": _signed_difference(val, reference)
        for s, val in zip(METHODS, values, strict=True)
    }
    return dict(
        **estimates,
        **differences,
        **{
            f"consensus_{unit}": consensus,
            f"tle_{unit}": reference,
            f"spread_{unit}": max(available) - min(available) if len(available) >= 2 else None,
            f"consensus_minus_tle_{unit}": consensus - reference
            if consensus is not None and reference is not None
            else None,
        },
        status="available" if available else "unavailable",
        method=method,
        sensors=len(available),
    )


def _signed_difference(new, old):
    return new - old if new is not None and old is not None else None


def _carrier_agreement(slots):
    """Use only direct preamble and qualified cyclic-prefix observations of the same frame."""
    delta = [
        (row["prefix_khz"] - row["preamble_khz"]) * 1000.0
        for row in slots
        if _finite(row.get("prefix_khz")) and _finite(row.get("preamble_khz"))
    ]
    absolute = [abs(d) for d in delta]
    p90 = None
    if absolute:
        p90 = (
            absolute[0] if len(absolute) == 1 else quantiles(absolute, n=10, method="inclusive")[8]
        )
    return dict(
        common_frames=len(delta),
        median_delta_hz=median(delta) if delta else None,
        p90_abs_delta_hz=p90,
    )


def _snapshot(report, source):
    if (
        report.get("schema") != "leo.rooftop-second-velocity-diagnostics/v1"
        or source["manifest_sha256"] != report["source_capture_sha256"]
        or source["channel"] != report["channel"]
        or source["duration_s"] != 1.0
        or source["sample_rate_hz"] != 60_000_000
        or not _finite(source["center_hz"])
        or source["center_hz"] <= 0
    ):
        raise ValueError("Incompatible LOS diagnostics and capture source")
    sky_hz = source["center_hz"] + STARLINK_LNB_LO_HZ
    numbers = [c["clock"] for c in report["clocks"]]
    if numbers != list(range(1, len(numbers) + 1)):
        raise ValueError("Invalid LOS clock roster")
    clocks = []
    for c in report["clocks"]:
        orb = c.get("orbit", {})
        epoch = orb.get("midpoint_utc_ns", source.get("midpoint_utc_ns"))
        bounds = orb.get("midpoint_bounds_utc_ns", source.get("midpoint_bounds_utc_ns"))
        if bounds is not None and (
            len(bounds) != 2
            or not all(type(v) is int for v in bounds)
            or type(epoch) is not int
            or not bounds[0] <= epoch <= bounds[1]
        ):
            raise ValueError("Invalid LOS midpoint time bounds")
        if source.get("midpoint_bounds_utc_ns") is not None and (
            bounds != source["midpoint_bounds_utc_ns"] or epoch != source.get("midpoint_utc_ns")
        ):
            raise ValueError("LOS orbit epoch differs from verified capture midpoint")
        candidate = orb.get("status") in {"position_candidate", "id_confirmed"} and bool(
            orb.get("norad")
        )
        association_reason = orb.get("reason")
        if candidate and (type(orb.get("midpoint_utc_ns")) is not int or bounds is None):
            candidate = False
            association_reason = "unverified_orbit_epoch"
        if candidate and (
            orb.get("sky_frequency_hz") != sky_hz or not _finite(orb.get("range_rate_mps"))
        ):
            raise ValueError("Orbit reference uses a different sky frequency or lacks range rate")
        measurements = {s: _measurement(c, s, sky_hz) for s in METHODS}
        assoc = orb["status"] if candidate else "unavailable"
        clocks.append(
            dict(
                clock=c["clock"],
                recording=report["recording"],
                source_capture_sha256=source["manifest_sha256"],
                norad=orb["norad"] if candidate else None,
                name=orb.get("name") if candidate else None,
                association=assoc,
                association_reason=association_reason,
                midpoint_utc_ns=epoch,
                midpoint_method=orb.get("midpoint_method", source.get("midpoint_method")),
                midpoint_bounds_utc_ns=bounds,
                time_uncertainty_s=orb.get(
                    "midpoint_time_uncertainty_s", source.get("time_uncertainty_s")
                ),
                sky_frequency_hz=sky_hz,
                station_sha256=orb.get("station_sha256"),
                tle_catalog_sha256=orb.get("catalog_sha256"),
                tle_element_epoch_ns=orb.get("element_epoch_utc_ns"),
                tle_range_rate_mps=orb.get("range_rate_mps") if candidate else None,
                tle_range_rate_time_excursion_mps=orb.get("range_rate_time_excursion_mps")
                if candidate
                else None,
                measurements=measurements,
                acceleration=_section(
                    [measurements[s]["acceleration_mps2"] for s in METHODS],
                    "mps2",
                    orb.get("range_accel_mps2") if candidate else None,
                ),
            )
        )
    return clocks


def validate_source(report, source):
    """Check eligibility and shape of historical inputs before admitting them to a current fit."""
    _snapshot(report, source)


def _compatible(source, other):
    return all(
        source[k] == other.get(k) for k in ("serial", "channel", "sample_rate_hz", "duration_s")
    ) and (
        source["tuning"] == other.get("tuning")
        or {source["tuning"], other.get("tuning")} <= TUNINGS
    )


def _earlier(row, previous):
    # Nonoverlapping timestamp bounds establish order even when reports were queued together.
    bounds = row["midpoint_bounds_utc_ns"]
    if not row["station_sha256"] or not bounds:
        return []
    return [
        p
        for p in previous
        if p["station_sha256"] == row["station_sha256"]
        and p["norad"] is not None
        and p["recording"] != row["recording"]
        and p["source_capture_sha256"] != row["source_capture_sha256"]
        and p["midpoint_bounds_utc_ns"]
        and p["midpoint_bounds_utc_ns"][1] < bounds[0]
        and p["midpoint_utc_ns"] is not None
        and p["midpoint_utc_ns"] < row["midpoint_utc_ns"]
    ]


def _reference(row):
    return dict(
        recording=row["recording"],
        clock=row["clock"],
        norad=row["norad"],
        association=row["association"],
        source_capture_sha256=row["source_capture_sha256"],
        sky_frequency_hz=row["sky_frequency_hz"],
        midpoint_utc_ns=row["midpoint_utc_ns"],
        tle_catalog_sha256=row["tle_catalog_sha256"],
        tle_element_epoch_ns=row["tle_element_epoch_ns"],
    )


def _change(row, history, ambiguity):
    match = [
        p
        for p in history
        if p["norad"] == row["norad"]
        and row["midpoint_utc_ns"] - p["midpoint_utc_ns"] <= 15_000_000_000
    ]
    latest = max((p["midpoint_utc_ns"] for p in match), default=None)
    neighbors = [p for p in match if p["midpoint_utc_ns"] == latest]
    out = dict(
        previous_recording=None, previous_clock=None, previous_observation=None, interval_s=None
    )
    if ambiguity or len(neighbors) != 1:
        why = (
            "missing_position_candidate"
            if row["norad"] is None
            else "ambiguous_clock_assignment"
            if ambiguity or len(neighbors) > 1
            else "no_prior_match_within_15s"
        )
        return dict(**_section([None] * 3, "mps"), **out, reason=why)
    old = neighbors[0]
    values = []
    for s in METHODS:
        metric = "empirical_mps" if s == "frame_stretch" else "apparent_mps"
        values.append(
            _signed_difference(row["measurements"][s][metric], old["measurements"][s][metric])
        )
    # The RF difference remains useful if the reference catalog changed between visits.
    # Only publish a reference difference on one consistent propagated element.
    same = bool(
        old["tle_catalog_sha256"]
        and old["tle_catalog_sha256"] == row["tle_catalog_sha256"]
        and old["tle_element_epoch_ns"] == row["tle_element_epoch_ns"]
    )
    ref = _signed_difference(row["tle_range_rate_mps"], old["tle_range_rate_mps"]) if same else None
    result = _section(values, "mps", ref)
    return dict(
        **result,
        reason=None if result["sensors"] else "no_common_midpoint_measurement",
        previous_recording=old["recording"],
        previous_clock=old["clock"],
        previous_observation=_reference(old),
        interval_s=(row["midpoint_utc_ns"] - latest) * 1e-9,
        reference_reason=None if same else "different_or_unverified_orbit_elements",
    )


def _absolute(row, source, history):
    # Calibration exposures from a different triplet and another catalog identity.
    donors = [
        p
        for p in history
        if row["norad"] is not None
        and p["norad"] != row["norad"]
        and p["recording"].split("-")[0] != row["recording"].split("-")[0]
        and 1_000_000_000 < row["midpoint_utc_ns"] - p["midpoint_utc_ns"] <= 900_000_000_000
        and all(p["measurements"][k]["cfo_hz"] is not None for k in METHODS[:2])
    ]
    # A repeated catalog label on simultaneous RF clocks cannot identify an
    # independent donor. Retain distinct candidate spacecraft at that exposure.
    counts = {}
    for p in donors:
        key = (p["recording"], p["norad"])
        counts[key] = counts.get(key, 0) + 1
    donors = [p for p in donors if counts[p["recording"], p["norad"]] == 1]
    latest = max((p["midpoint_utc_ns"] for p in donors), default=None)
    donors = [p for p in donors if p["midpoint_utc_ns"] == latest]
    offsets = {}
    values = []
    for k in METHODS[:2]:
        # f_rx - f_geometric = f_rx + v_orbit*f_sky/c at each donor's own tuning.
        bias = (
            median(
                [
                    p["measurements"][k]["cfo_hz"]
                    + p["tle_range_rate_mps"] * p["sky_frequency_hz"] / C
                    for p in donors
                ]
            )
            if donors
            else None
        )
        offsets[k + "_bias_hz"] = bias
        cfo = row["measurements"][k]["cfo_hz"]
        values.append(
            -C * (cfo - bias) / row["sky_frequency_hz"]
            if cfo is not None and bias is not None
            else None
        )
    bounds = row["midpoint_bounds_utc_ns"]
    qualified = (
        row["norad"] is not None
        and bounds
        and bounds[0] > calibration.LATEST_TRAINING_BOUND_NS
        and row["station_sha256"] == calibration.STATION_SHA256
        and source["serial"] == calibration.SERIAL
        and source["channel"] == 2
        and source["tuning"] in TUNINGS
    )
    bias = calibration.bias_mps(row["norad"]) if qualified else None
    timing = row["measurements"]["frame_stretch"]["empirical_mps"]
    values.append(timing + bias if timing is not None and bias is not None else None)
    result = _section(values, "mps", row["tle_range_rate_mps"])
    reason = (
        None
        if result["sensors"] == 3
        else "missing_position_candidate"
        if row["norad"] is None
        else "no_recent_carrier_donor"
        if not donors
        else "incomplete_calibrated_measurements"
    )
    return dict(
        **result,
        reason=reason,
        donor_recording=donors[0]["recording"] if donors else None,
        donor_age_s=(row["midpoint_utc_ns"] - latest) * 1e-9 if donors else None,
        donor_observations=[_reference(p) for p in donors],
        **offsets,
        frame_stretch_bias_mps=bias,
        timing_training_sha256=calibration.TRAINING_CLOCKS_SHA256 if bias is not None else None,
    )


def build(report, source, *, previous=()):
    """Analyze sealed RF diagnostics; previous is an iterable of (diagnostics, source) tuples."""
    clocks = _snapshot(report, source)
    older = []
    if any(c["norad"] is not None for c in clocks):
        for p, src in previous:
            if _compatible(source, src):
                older.extend(_snapshot(p, src))
    for row, native in zip(clocks, report["clocks"], strict=True):
        row["carrier_agreement"] = _carrier_agreement(native.get("slots", ()))
        history = (
            _earlier(row, older)
            if row["norad"] is not None and row["midpoint_utc_ns"] is not None
            else []
        )
        ambiguous = row["norad"] is not None and sum(c["norad"] == row["norad"] for c in clocks) > 1
        row["change"] = _change(row, history, ambiguous)
        row["absolute"] = _absolute(row, source, history)
    top = clocks[0] if clocks else {}
    return dict(
        schema=SCHEMA,
        algorithm_name="FULLSAMP05",
        recording=report["recording"],
        status="analyzed" if clocks else "no_clock",
        source_capture_sha256=source["manifest_sha256"],
        channel=source["channel"],
        serial=source["serial"],
        tuning=source["tuning"],
        sample_rate_hz=source["sample_rate_hz"],
        sky_frequency_hz=source["center_hz"] + STARLINK_LNB_LO_HZ,
        midpoint_utc_ns=top.get("midpoint_utc_ns", source.get("midpoint_utc_ns")),
        time_uncertainty_s=top.get("time_uncertainty_s", source.get("time_uncertainty_s")),
        range_rate_convention="positive_receding",
        frame_timing_sign="empirically_reversed",
        timing_calibration_source=dict(
            training_clocks_sha256=calibration.TRAINING_CLOCKS_SHA256,
            orbit_roster_sha256=calibration.ORBIT_ROSTER_SHA256,
            latest_training_bound_utc_ns=calibration.LATEST_TRAINING_BOUND_NS,
            clocks=81,
            spacecraft=len(calibration.OFFSETS_MPS),
            exclude_target_norad=True,
        ),
        clocks=clocks,
    )
