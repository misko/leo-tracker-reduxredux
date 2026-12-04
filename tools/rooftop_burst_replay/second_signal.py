"""Independent preamble and cyclic-prefix measurements for verified one-second IQ."""

import json
from pathlib import Path

import numpy as np

from . import frame_prefix, preamble_peak, second_signal_plots, sync

ORDERS = ("linear", "quadratic", "cubic")
VISIBLE, SPARSE, UNSEEN = "present", "transition_or_sparse", "no_nearby_evidence"
EPOCH_S = 0.5
PREFIX_SPAN = int(frame_prefix.SYMBOLS[-1] * frame_prefix.SLOT + frame_prefix.FFT)


def visibility(slots, anchor_slots, radius=12):
    """Infer each slot's local visibility using only the other random folds' anchors."""
    labels = np.array([s["fold"] for s in slots])
    is_anchor = np.isin(np.arange(len(slots)), list(anchor_slots))
    states = []
    for i in range(len(slots)):
        near = np.arange(max(0, i - radius), min(len(slots), i + radius + 1))
        other = near[labels[near] != labels[i]]
        found = other[is_anchor[other]]
        state = SPARSE
        if len(other) >= 3:
            if not len(found):
                state = UNSEEN
            elif (
                len(found) >= max(3, 0.35 * len(other))
                and (found[0] < i or other[0] > i)
                and (found[-1] > i or other[-1] < i)
            ):
                state = VISIBLE
        states.append(state)
    return states


def prefix_pass(measurement):
    return (
        measurement is not None
        and bool(measurement["positive"][0])
        and abs(measurement["residual_hz"]) <= 50_000
        and measurement["half_delta_hz"] <= 10_000
    )


def _measure(iq, source, tracks):
    arc = sync.source_aperture(source)
    templates = [
        ref / np.linalg.norm(ref)
        for ref in sync.wide.sync_templates(sync.wide.axis_model("X")[1], arc.center_bin, arc.width)
    ]
    lag = sync.ARM_SPECS["target"][1]
    n = np.arange(len(templates[0]))
    rotations = {}
    all_rows = []
    for track in tracks:
        rows = []
        for i, slot in enumerate(track["slots"]):
            if i != slot["slot"]:
                raise ValueError("one-second measurements require consecutive clock slots")
            seed, target = slot["seed"], slot["target"]
            start = slot["predicted_sample"]
            if start is None:
                start = seed["sample_index"] if seed else i * sync.TICK
            controls = [sum(c["sync"]) for c in slot["controls"].values() if c]
            row = dict(
                slot=i,
                fold=slot["fold"],
                time_s=start / sync.RATE,
                target_score=sum(target["sync"]) if target else None,
                control_score=float(np.median(controls)) if controls else None,
                published_pass=bool(target and target["accepted"]),
            )
            rows.append(row)
            if not seed:
                continue
            frequencies = seed["cfo_hz"] + preamble_peak.FREQUENCY_OFFSETS_HZ
            if seed["cfo_hz"] not in rotations:
                rotations[seed["cfo_hz"]] = np.exp(
                    -2j * np.pi * np.outer(n, frequencies) / sync.RATE
                ).astype("complex64")
            peak = preamble_peak.observe(
                iq, seed["sample_index"], 0, lag, templates, frequencies, rotations[seed["cfo_hz"]]
            )
            if not peak or not peak["strict"] or peak["edge"]:
                continue
            start = peak["start_sample"]
            row.update(
                time_s=start / sync.RATE,
                start_sample=start,
                preamble_khz=peak["cfo_hz"] / 1000,
                delay_ns=(start - i * sync.TICK) * 1e9 / sync.RATE,
            )
            # The independent preamble selects the 234.375 kHz prefix alias branch.
            branch = target["cfo_hz"] if target else peak["cfo_hz"]
            period = slot.get("period_samples") or sync.TICK
            phys = frame_prefix.measure(iq, start, branch, arc.center_bin, period=period)
            decoy = frame_prefix.measure(
                iq, start, branch, arc.center_bin, period=period, lag=frame_prefix.FFT + 64
            )
            row["prefix_wrong_lag_pass"] = prefix_pass(decoy)
            if prefix_pass(phys) and not row["prefix_wrong_lag_pass"]:
                row["prefix_khz"] = (branch + phys["residual_hz"]) / 1000
        all_rows.append(rows)
    # Flag concurrent clocks using all independent anchors or published strict starts.
    # This is a diagnostic about overlapping time support, without transmitter attribution.
    good_times = [
        np.array(sorted(r["time_s"] for r in rows if "start_sample" in r or r["published_pass"]))
        for rows in all_rows
    ]
    for i, rows in enumerate(all_rows):
        others = [times for j, times in enumerate(good_times) if i != j and len(times)]
        for row in rows:
            if "prefix_khz" in row:
                row["overlaps_other_clock"] = any(
                    np.any(abs(times - row["time_s"]) < PREFIX_SPAN / sync.RATE) for times in others
                )
    return all_rows


def _derivative_intervals(slots, t, y, degree):
    blocks, ix = np.unique(slots // 25, return_inverse=True)
    if len(blocks) < 6:
        return None, None
    design = np.polynomial.polynomial.polyvander((t - EPOCH_S) / EPOCH_S, degree)
    n = len(blocks)
    gram = np.stack([design[ix == k].T @ design[ix == k] for k in range(n)])
    product = np.stack([design[ix == k].T @ y[ix == k] for k in range(n)])
    lo = np.array([t[ix == k].min() <= EPOCH_S for k in range(n)])
    hi = np.array([t[ix == k].max() >= EPOCH_S for k in range(n)])
    counts = np.random.default_rng(71781).multinomial(n, np.full(n, 1 / n), size=500)
    g = (counts @ gram.reshape(n, -1)).reshape(-1, degree + 1, degree + 1)
    eligible = (counts @ lo > 0) & (counts @ hi > 0) & (np.linalg.cond(g) < 1e9)
    if eligible.sum() < 100:
        return None, None
    rhs = (counts[eligible] @ product)[..., None]
    coefficients = np.linalg.solve(g[eligible], rhs)[:, :, 0]
    slopes = np.quantile(coefficients[:, 1] / EPOCH_S, [0.025, 0.975]).tolist()
    curvatures = None
    if degree >= 2:
        curvatures = np.quantile(2 * coefficients[:, 2] / EPOCH_S**2, [0.025, 0.975]).tolist()
    return slopes, curvatures


def compare_orders(rows, key):
    """Score the same randomly held slots within each training span for all three orders."""
    selected = [r for r in rows if key in r]
    result = dict(measured=len(selected), held=0, orders={})
    if len(selected) < 16:
        return dict(result, status="insufficient_anchors")
    slots, folds, t, y = (
        np.asarray([r[k] for r in selected]) for k in ("slot", "fold", "time_s", key)
    )
    if set(folds) != set(range(4)) or np.ptp(t) < 0.015:
        return dict(result, status="insufficient_random_fold_coverage")
    assignments = []
    for fold in range(4):
        train = folds != fold
        if train.sum() < 8 or np.ptp(t[train]) < 0.015:
            return dict(result, status="insufficient_training_span")
        held = ~train & (t >= min(t[train])) & (t <= max(t[train]))
        assignments.append((train, held))
    count = sum(int(h.sum()) for _, h in assignments)
    if not count:
        return dict(result, status="no_held_slots_in_training_span")
    result.update(status="measured", held=count, span_s=[float(t.min()), float(t.max())])
    covers_midpoint = t.min() <= EPOCH_S <= t.max()
    z = (t - EPOCH_S) / EPOCH_S
    for degree, name in enumerate(ORDERS, 1):
        design = np.polynomial.polynomial.polyvander(z, degree)
        loss = 0.0
        for train, held in assignments:
            fit = np.linalg.lstsq(design[train], y[train], rcond=None)[0]
            loss += float(abs(y[held] - design[held] @ fit).sum())
        fit = np.linalg.lstsq(design, y, rcond=None)[0]
        intervals = _derivative_intervals(slots, t, y, degree) if covers_midpoint else (None, None)
        result["orders"][name] = dict(
            coefficients=fit.tolist(),
            held_mae=loss / count,
            midpoint_slope=float(fit[1] / EPOCH_S) if covers_midpoint else None,
            midpoint_curvature=float(2 * fit[2] / EPOCH_S**2)
            if covers_midpoint and degree >= 2
            else None,
            slope_95=intervals[0],
            curvature_95=intervals[1],
        )
    return result


def publish(output, source, measured, clocks, iq, motion_orders, orbit_rows=None):
    """Render full-view diagnostics from the worker's in-memory, verified science interval."""
    if source["duration_s"] != 1.0 or source["sample_rate_hz"] != sync.RATE:
        raise ValueError("one-second diagnostics require the full 60 MS/s interval")
    tracks = measured["tracks"]
    if len(tracks) != len(clocks):
        raise ValueError("FULLSAMP03 clock and synchronization ledgers disagree")
    all_rows = _measure(iq, source, tracks) if tracks else []
    results = []
    for number, (rows, clock) in enumerate(zip(all_rows, clocks, strict=True), 1):
        if clock["clock"] != number:
            raise ValueError("motion ledger order differs from the synchronization clock order")
        states = visibility(rows, {r["slot"] for r in rows if "delay_ns" in r})
        for row, state in zip(rows, states, strict=True):
            row["visibility"] = state
        results.append(
            dict(
                clock=number,
                slots=rows,
                fields={
                    k: compare_orders(rows, k) for k in ("delay_ns", "preamble_khz", "prefix_khz")
                },
                motion=motion_orders.get(
                    number, {"status": "unavailable", "reason": "No fitted X/Y motion"}
                ),
                orbit=(orbit_rows or {}).get(
                    number, {"status": "unavailable", "reason": "No causal orbit association"}
                ),
            )
        )
    report = dict(
        schema="leo.rooftop-second-velocity-diagnostics/v1",
        recording=Path(source["path"]).name,
        channel=source["channel"],
        source_capture_sha256=source.get("manifest_sha256"),
        seed_count=measured.get("seed_count", 0),
        clocks=results,
        random_frame_holdout=measured.get("holdout"),
        epoch_s=EPOCH_S,
        polynomial_time_scale_s=EPOCH_S,
        slope_interval=dict(method="25-slot occupied block bootstrap", seed=71781, draws=500),
        visibility_radius_slots=12,
    )
    output = Path(output)
    (output / "velocity-diagnostics.json").write_text(json.dumps(report, allow_nan=False) + "\n")
    second_signal_plots.publish(report, output)
    return report
