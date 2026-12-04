"""Screen power-of-two position/velocity aliases using fleet geometry and training RF.

The fleet envelope is empirical. Each returned scale and its RF score belongs to
one training fold and one physical placement. No spacecraft identity is an input.
"""

import itertools
import re
from collections import Counter

import numpy as np
from sgp4.api import SatrecArray

from leo.sky.frames import greenwich_mean_sidereal_time_rad, julian_day_from_utc_ns, teme_to_ecef
from leo.sky.propagation import parse_element_sets

HOUR_NS = 3_600_000_000_000
MAX_AGE_NS = 72 * HOUR_NS
# Allow for TLE uncertainty and incompleteness before declaring an alias suspicious.
RADIUS_ALLOWANCE_M = 100_000.0
SPEED_ALLOWANCE_MPS = 200.0
MIN_FLEET = 1_000
MIN_FRESH_FRACTION = 0.9
SCALES = np.array(list(itertools.product((1.0, 0.5, 2.0), repeat=2)))
EXPONENT_BITS = np.arange(52, 63, dtype=np.uint64)
HALF_BURST_S = 0.1
LOCAL_SPEED_RADIUS_MPS = np.sqrt(2) * 7.8125


def local_position_radius(half_window_s):
    """Allow for the local X/Y search displacement at the ends of this view."""
    return np.sqrt(2) * (0.5 + half_window_s * 7.8125)


def fleet_envelope(before_arm_utc_ns, after_close_utc_ns, archive):
    """Resolve a verified pre-arm snapshot via the caller's read-only TLE archive port."""
    result = dict(status="unavailable", method="causal-starlink-fleet-v1")
    if not (
        isinstance(before_arm_utc_ns, int)
        and isinstance(after_close_utc_ns, int)
        and 0 < before_arm_utc_ns < after_close_utc_ns <= np.iinfo(np.int64).max
    ):
        return dict(result, reason="missing_or_invalid_capture_bracket")
    if archive is None:
        return dict(result, reason="no_archive")
    midpoint = (before_arm_utc_ns + after_close_utc_ns) // 2
    try:
        ref = archive.select_latest_before(before_arm_utc_ns, "space-track")
        result.update(
            catalog_sha256=ref.sha256,
            collected_utc_ns=ref.collected_utc_ns,
            frame="rotating ECEF",
            before_arm_utc_ns=before_arm_utc_ns,
            evaluation_utc_ns=midpoint,
        )
        if not 0 < before_arm_utc_ns - ref.collected_utc_ns <= MAX_AGE_NS:
            return dict(result, reason="catalog_outside_causal_freshness_window")
        catalog = parse_element_sets(archive.read(ref))
    except (OSError, RuntimeError, ValueError) as exc:
        return dict(result, reason="catalog_unavailable_or_invalid", detail=str(exc))
    # Count distinct named spacecraft so duplicate records cannot create fleet coverage.
    latest = {}
    epochs = catalog.element_epoch_utc_ns()
    named = set()
    for i, (name, number) in enumerate(zip(catalog.names, catalog.satellite_numbers, strict=True)):
        if re.fullmatch(r"STARLINK[- ]\d+", name.strip(), flags=re.I):
            named.add(number)
            if 0 <= before_arm_utc_ns - epochs[i] <= MAX_AGE_NS and (
                number not in latest or epochs[i] > epochs[latest[number]]
            ):
                latest[number] = i
    result.update(named_spacecraft=len(named), fresh_spacecraft=len(latest))
    if len(latest) < MIN_FLEET or len(latest) < MIN_FRESH_FRACTION * len(named):
        return dict(result, reason="incomplete_or_stale_fleet")
    jd, fraction = julian_day_from_utc_ns(midpoint)
    sats = SatrecArray([catalog.satellites[i] for i in latest.values()])
    error, position, velocity = sats.sgp4(jd, fraction)
    angle = greenwich_mean_sidereal_time_rad(jd, fraction)
    pos, vel = teme_to_ecef(position[:, 0], velocity[:, 0], angle)
    good = (error[:, 0] == 0) & np.isfinite(pos).all(axis=1) & np.isfinite(vel).all(axis=1)
    result["propagated_spacecraft"] = int(good.sum())
    if good.sum() < max(MIN_FLEET, MIN_FRESH_FRACTION * len(named)):
        return dict(result, reason="incomplete_fleet_propagation")
    radius = np.linalg.norm(pos[good], axis=1) * 1000
    speed = np.linalg.norm(vel[good], axis=1) * 1000
    radial = np.abs(np.einsum("ij,ij->i", pos[good], vel[good])) * 1e6 / radius
    min_r, max_r = float(radius.min()), float(radius.max())
    min_v, max_v = float(speed.min()), float(speed.max())
    max_radial = float(radial.max())
    return dict(
        result,
        status="available",
        fleet_max_radius_m=max_r,
        fleet_min_radius_m=min_r,
        radius_allowance_m=RADIUS_ALLOWANCE_M,
        radius_limit_m=max_r + RADIUS_ALLOWANCE_M,
        radius_floor_m=max(0.0, min_r - RADIUS_ALLOWANCE_M),
        fleet_max_speed_mps=max_v,
        fleet_min_speed_mps=min_v,
        fleet_max_abs_radial_speed_mps=max_radial,
        speed_allowance_mps=SPEED_ALLOWANCE_MPS,
        speed_limit_mps=max_v + SPEED_ALLOWANCE_MPS,
        speed_floor_mps=max(0.0, min_v - SPEED_ALLOWANCE_MPS),
        radial_speed_limit_mps=max_radial + SPEED_ALLOWANCE_MPS,
    )


def projected_orbit_possible(positions, velocities, envelope):
    """Check whether the missing Z and Vz could satisfy even loose fleet bounds.

    |Z Vz| must be consistent with both independently padded radius/speed
    intervals and |X Vx + Y Vy + Z Vz| <= Rmax * max(|radial speed|).
    These are necessary conditions only. They do not infer Z or Vz.
    """
    if "radial_speed_limit_mps" not in envelope:
        return np.ones(len(positions), dtype=bool)
    r_max, r_min = envelope["radius_limit_m"], envelope["radius_floor_m"]
    v_max, v_min = envelope["speed_limit_mps"], envelope["speed_floor_mps"]
    radial = envelope["radial_speed_limit_mps"]
    if not np.isfinite([r_min, v_min, radial]).all() or not (
        0 <= r_min <= r_max and 0 <= v_min <= v_max and radial >= 0
    ):
        raise ValueError("Invalid fleet radius, speed or radial speed interval")
    rho = np.linalg.norm(positions, axis=1)
    speed = np.linalg.norm(velocities, axis=1)
    half = envelope.get("half_window_s", HALF_BURST_S)
    dr = half * speed + local_position_radius(half)
    dv = LOCAL_SPEED_RADIUS_MPS
    z_min = np.sqrt(np.maximum(0, r_min**2 - (rho + dr) ** 2))
    z_max = np.sqrt(np.maximum(0, r_max**2 - np.maximum(0, rho - dr) ** 2))
    vz_min = np.sqrt(np.maximum(0, v_min**2 - (speed + dv) ** 2))
    vz_max = np.sqrt(np.maximum(0, v_max**2 - np.maximum(0, speed - dv) ** 2))
    dot_xy = abs(np.einsum("ij,ij->i", positions, velocities))
    slack = r_max * radial + rho * dv + speed * dr + dr * dv
    return (z_min * vz_min <= dot_xy + slack) & (z_max * vz_max >= dot_xy - slack)


def select_exponents(
    midpoint_xy, velocity_xy, train_times_from_midpoint_s, train_soft_xy, envelope
):
    """Rank feasible X/Y exponent alternatives using strictly training frames of one arm.

    Return the original fit alongside an explicit abstention when geometry or RF
    cannot resolve it. A two-standard-error training margin is a stability
    diagnostic, not a calibrated probability. Controls use the identical rule.
    """
    midpoint, velocity = (np.asarray(a, dtype=float) for a in (midpoint_xy, velocity_xy))
    t = np.asarray(train_times_from_midpoint_s, dtype=float)
    obs = np.asarray(train_soft_xy)
    if (
        midpoint.shape != (2,)
        or velocity.shape != (2,)
        or t.ndim != 1
        or obs.shape != (len(t), 2, 64)
        or not all(np.all(np.isfinite(a)) for a in (t, midpoint, velocity))
    ):
        raise ValueError("Expected finite X/Y model parameters, frame times and frame × XY × 64 RF")
    base = dict(
        midpoint_m=midpoint.tolist(),
        velocity_mps=velocity.tolist(),
        scales=[1.0, 1.0],
        original_midpoint_m=midpoint.tolist(),
        original_velocity_mps=velocity.tolist(),
        training_frames=len(t),
        alternatives=[],
        ambiguous=True,
        original_feasible=None,
    )
    if not envelope or envelope.get("status") != "available":
        return dict(base, status="envelope_unavailable")
    limit_r, limit_v = envelope["radius_limit_m"], envelope["speed_limit_mps"]
    if not np.isfinite([limit_r, limit_v]).all() or min(limit_r, limit_v) <= 0:
        raise ValueError("Expected positive finite fleet limits")
    positions, velocities = SCALES * midpoint, SCALES * velocity
    half = envelope.get("half_window_s", HALF_BURST_S)
    endpoints = (
        positions[:, None, :] + np.array([-half, half])[None, :, None] * velocities[:, None, :]
    )
    rho = np.max(np.linalg.norm(endpoints, axis=2), axis=1)
    speed = np.linalg.norm(velocities, axis=1)
    feasible = (rho + local_position_radius(half) <= limit_r) & (
        speed + LOCAL_SPEED_RADIUS_MPS <= limit_v
    )
    projected = projected_orbit_possible(positions, velocities, envelope)
    indices = np.flatnonzero(feasible)
    base.update(
        original_feasible=bool(feasible[0] and projected[0]),
        original_within_upper_limits=bool(feasible[0]),
        original_projected_orbit_possible=bool(projected[0]),
        original_max_xy_radius_m=float(rho[0]),
        original_xy_speed_mps=float(speed[0]),
    )
    if not len(indices):
        return dict(base, status="no_feasible_alternative")
    soft = obs[:, :, 52:63]
    # Use identical RF sites for all hypotheses. Missing values carry no weight.
    mask = np.isfinite(soft)
    counts = mask.sum(axis=(1, 2))
    good = counts > 0
    if good.sum() < 2:
        return dict(base, status="insufficient_exponent_evidence")
    soft = np.where(mask[good], soft[good], 0)
    predicted = positions[indices, None] + velocities[indices, None] * t[None, good, None]
    bits = (predicted.view(np.uint64)[..., None] >> EXPONENT_BITS) & 1
    per_frame = ((1.0 - 2.0 * bits) * soft).sum(axis=(2, 3)) / counts[good]
    scores = per_frame.mean(axis=1)
    order = np.argsort(-scores, kind="stable")
    win = indices[order[0]]
    alternatives = [
        dict(
            scales=SCALES[indices[j]].tolist(),
            train_exponent_score=float(scores[j]),
            max_xy_radius_m=float(rho[indices[j]]),
            xy_speed_mps=float(speed[indices[j]]),
            projected_orbit_possible=bool(projected[indices[j]]),
        )
        for j in order
    ]
    gap = stderr = None
    if len(order) > 1:
        paired = per_frame[order[0]] - per_frame[order[1]]
        gap = float(paired.mean())
        stderr = float(np.std(paired, ddof=1) / np.sqrt(len(paired)))
    resolved = gap is not None and gap > 2 * stderr
    base.update(
        alternatives=alternatives,
        preferred_scales=SCALES[win].tolist(),
        training_score_margin=gap,
        paired_frame_standard_error=stderr,
        ambiguous=not resolved or bool(feasible[0] and win != 0),
    )
    if feasible[0]:
        if not projected[0]:
            # A possible wrong velocity basin need not be an exponent alias.
            # Withhold it without turning the fleet prior into coordinate evidence.
            return dict(base, status="incompatible_projected_orbit", ambiguous=True)
        return dict(base, status="original_feasible")
    if not resolved:
        return dict(base, status="ambiguous_alternatives")
    if not projected[win]:
        return dict(base, status="incompatible_projected_orbit", ambiguous=True)
    return dict(
        base,
        status="scaled_from_exponent_evidence",
        scales=SCALES[win].tolist(),
        midpoint_m=positions[win].tolist(),
        velocity_mps=velocities[win].tolist(),
    )


def _moving_evidence(position, velocity, original_x, original_v, t, obs):
    """Compare one prospective local line to stationary and reversed motion on training signs."""
    widths = np.spacing(max(abs(position), 1.0)) * np.exp2(np.arange(52))
    sites = np.flatnonzero((widths >= 4.0) & (widths <= 1024.0)).astype(np.uint64)
    trajectories = np.stack(
        (
            position + velocity * t,
            np.full_like(t, position),
            position - velocity * t,
            original_x + original_v * t,
        )
    )
    signs = 1.0 - 2.0 * ((trajectories.view(np.uint64)[..., None] >> sites) & 1)
    finite = np.isfinite(obs[:, sites]).all(axis=0)
    varying = np.minimum((signs[0] < 0).sum(axis=0), (signs[0] > 0).sum(axis=0)) >= 3
    tested = finite & varying
    if not tested.any():
        return None
    scores = (signs[:, :, tested] * obs[:, sites[tested]]).mean(axis=(1, 2))
    return dict(
        bit_indices=sites[tested].astype(int).tolist(),
        motion=float(scores[0]),
        stationary=float(scores[1]),
        reversed=float(scores[2]),
        original_motion=float(scores[3]),
        margin=float(scores[0] - max(0.0, *scores[1:])),
    )


def _try_alternates(original_decision, x0, v0, xx, vv, t, obs, envelope, method):
    checks = [_moving_evidence(xx[k], vv[k], x0[k], v0[k], t, obs[:, k]) for k in range(2)]
    candidates = []
    for axes in ((0,), (1,), (0, 1)):
        include = np.array(axes)
        if any(checks[k] is None or checks[k]["margin"] <= 0 for k in axes):
            continue
        x, v = x0.copy(), v0.copy()
        x[include], v[include] = xx[include], vv[include]
        half = envelope.get("half_window_s", HALF_BURST_S)
        ends = x + np.array([-half, half])[:, None] * v
        if (
            np.linalg.norm(ends, axis=1).max() + local_position_radius(half)
            > envelope["radius_limit_m"]
            or np.linalg.norm(v) + LOCAL_SPEED_RADIUS_MPS > envelope["speed_limit_mps"]
            or not projected_orbit_possible(x[None], v[None], envelope)[0]
        ):
            continue
        candidates.append((axes, x, v))
    diagnostics = dict(
        method=method,
        alternate_midpoint_m=xx.tolist(),
        alternate_velocity_mps=vv.tolist(),
        axis_training_checks=checks,
        feasible_axis_combinations=[list(c[0]) for c in candidates],
    )
    if not candidates:
        return dict(original_decision, basin_check=diagnostics)
    # Preserve each already feasible coordinate when switching the other suffices.
    # If X-only and Y-only can both explain the same geometry, retain the ambiguity.
    single = [row for row in candidates if len(row[0]) == 1]
    if len(single) > 1:
        return dict(original_decision, basin_check=diagnostics)
    axes, x, v = (single or candidates)[0]
    return dict(
        original_decision,
        status="rescued_velocity_basin",
        ambiguous=False,
        basin_check=dict(diagnostics, replaced_axes=["XY"[a] for a in axes]),
        midpoint_m=x.tolist(),
        velocity_mps=v.tolist(),
    )


def rescue_velocity_basin(
    original_decision, alt_midpoint_xy, alt_velocity_xy, t_train, train_soft_xy, envelope
):
    """Try training-only RF alternatives for otherwise unresolved, infeasible X/Y fits."""
    if original_decision["original_feasible"] is not False or original_decision["status"] in (
        "scaled_from_exponent_evidence",
        "rescued_velocity_basin",
    ):
        return original_decision
    x0, v0 = (
        np.asarray(original_decision[key])
        for key in ("original_midpoint_m", "original_velocity_mps")
    )
    xx, vv = np.asarray(alt_midpoint_xy, dtype=float), np.asarray(alt_velocity_xy, dtype=float)
    if xx.shape != (2,) or vv.shape != (2,) or not np.isfinite([xx, vv]).all():
        raise ValueError("Expected finite alternate X/Y midpoint and velocity")
    t, obs = np.asarray(t_train, dtype=float), np.asarray(train_soft_xy)
    if t.ndim != 1 or obs.shape != (len(t), 2, 64) or not np.isfinite(t).all():
        raise ValueError("Expected training times and frame × XY × 64 observations")
    return _try_alternates(
        original_decision, x0, v0, xx, vv, t, obs, envelope, "local_upper_fraction"
    )


def summarize_folds(decisions):
    """Report the dispersion of one arm's independent training fits and any abstentions."""
    counts = Counter(d["status"] for d in decisions)
    all_feasible = bool(decisions) and all(
        d["original_feasible"] is True
        or d["status"] in ("scaled_from_exponent_evidence", "rescued_velocity_basin")
        for d in decisions
    )
    velocities = np.array([d["velocity_mps"] for d in decisions])
    return dict(
        folds=len(decisions),
        all_folds_feasible=all_feasible,
        ambiguous_folds=sum(bool(d["ambiguous"]) for d in decisions),
        corrected_folds=counts["scaled_from_exponent_evidence"],
        rescued_velocity_folds=counts["rescued_velocity_basin"],
        status_counts=dict(counts),
        velocity_span_mps=np.ptp(velocities, axis=0).tolist() if len(velocities) else None,
        geometry_screened_velocity_mps=np.median(velocities, axis=0).tolist()
        if all_feasible
        else None,
    )
