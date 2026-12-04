"""Render measured carrier and frame-clock curves from an existing synchronization ledger."""

from pathlib import Path

import numpy as np
from matplotlib.figure import Figure

from leo.contracts.starlink_frequency import STARLINK_LNB_LO_HZ

from . import linear_carrier, preamble_peak, render, sync

FILES = {"carrier": "carrier-doppler.png", "stretch": "frame-stretch.png"}


def clock_observations(track, source):
    """Whole-sample blind arrival measurements and received CFO, before cross-frame fitting."""
    rate = source["sample_rate_hz"]
    seeds = [(s["slot"], s["seed"]) for s in track["slots"] if s.get("seed") is not None]
    k = np.asarray([s[0] for s in seeds])
    samples = np.asarray([s[1]["sample_index"] for s in seeds], dtype=float)
    received_khz = np.asarray([s[1]["cfo_hz"] for s in seeds], dtype=float) / 1000
    nominal = sync.TICK / sync.RATE
    # Relative to a perfect 750 Hz frame clock, including its arbitrary starting phase.
    delay_us = (samples / rate - k * nominal) * 1e6
    t = k * nominal
    quad = None
    if len(k) >= 8 and np.ptp(t) >= 0.015:
        # Center time for conditioning. Differentiation gives µs/s, numerically ppm.
        reference = float(np.mean(t))
        poly = np.polynomial.polynomial.polyfit(t - reference, delay_us, 2)
        quad = dict(coefficients=poly, reference_s=reference)
    return dict(
        k=k,
        time_s=samples / rate,
        delay_us=delay_us,
        received_khz=received_khz,
        nominal_period_s=nominal,
        quadratic=quad,
    )


def _carrier(track, observations, axes, duration, rate, measurements=()):
    offset, change = axes
    t = observations["time_s"]
    offset.scatter(
        t,
        observations["received_khz"],
        s=14,
        alpha=0.45,
        marker="s",
        color=render.GREY,
        label="Acquisition peak · 10 kHz grid",
    )
    local_step = np.diff(preamble_peak.FREQUENCY_OFFSETS_HZ)[0] / 1000
    for field, label, color, marker in (
        ("preamble_khz", f"Local preamble · {local_step:g} kHz grid", render.BLUE, "."),
        ("prefix_khz", "Cyclic prefix · phase estimate", render.ORANGE, "x"),
    ):
        points = [(r["time_s"], r[field]) for r in measurements if field in r]
        if points:
            xx, yy = zip(*points, strict=True)
            offset.scatter(
                xx, yy, s=15, alpha=0.68, color=color, marker=marker, linewidths=0.8, label=label
            )
    full = track.get("full_window_fit") or {}
    if full.get("status") == "fitted":
        grid = np.array([min(t), max(t)]) if len(t) >= 2 else np.array([0, duration])
        reference = full["reference_time_s"]
        offset_khz = full["cfo_hz"] / 1000
        slope = full["slope_hz_s"] / 1000
        delta = slope * (grid - reference)
        offset.plot(
            grid,
            offset_khz + delta,
            color=render.TEAL,
            lw=2,
            label=f"Carrier fit · {linear_carrier.STEP_HZ} Hz midpoint grid",
        )
        change.plot(
            grid, delta, color=render.TEAL, lw=2, label=f"Full-window slope {slope:+.2f} kHz/s"
        )
        # A fold can extrapolate across a long silence with a very different slope.
        # Show predictions only inside that fold's measured training span.
        held = []
        for fold in {s.get("fold") for s in track["slots"]}:
            training = [
                s["seed"]["sample_index"]
                for s in track["slots"]
                if s.get("seed") and (fold is None or s.get("fold") != fold)
            ]
            if not training:
                continue
            lo, hi = min(training), max(training)
            held.extend(
                s
                for s in track["slots"]
                if s.get("fold") == fold
                and s.get("target")
                and s.get("predicted_sample") is not None
                and lo <= s["predicted_sample"] <= hi
            )
        if held:
            change.scatter(
                [s["predicted_sample"] / rate for s in held],
                [s["target"]["cfo_hz"] / 1000 - offset_khz for s in held],
                s=5,
                alpha=0.25,
                color=render.GREY,
                label="Random-held predictions within training span",
            )
        change.axhline(0, lw=0.7, color=render.GREY)
        change.set_title(
            f"Relative to the full fit at {1000 * reference:.1f} ms "
            f"({offset_khz:+.1f} kHz received)",
            loc="left",
            fontsize=9,
        )
    else:
        change.text(
            0.02, 0.5, "No qualified full-window frequency fit.", transform=change.transAxes
        )
    offset.set_ylabel("Received CFO (kHz)")
    change.set_ylabel("Relative CFO (kHz)")


def _stretch(track, observations, axes, duration, rate):
    arrival, stretch = axes
    k, t = observations["k"], observations["time_s"]
    nominal = observations["nominal_period_s"]
    delays = observations["delay_us"]
    delay_ref = float(np.median(delays)) if len(delays) else 0
    arrival.scatter(
        t, delays - delay_ref, s=13, alpha=0.55, color=render.BLUE, label="Blind preamble arrival"
    )
    full = track.get("full_window_fit") or {}
    if "period_samples" in full and "origin_samples" in full:
        grid = np.array([min(k), max(k)]) if len(k) >= 2 else np.array([0, duration / nominal])
        time = (full["origin_samples"] + grid * full["period_samples"]) / rate
        period = full["period_samples"] / rate
        drift = (full["origin_samples"] / rate + grid * (period - nominal)) * 1e6
        arrival.plot(
            time, drift - delay_ref, color=render.TEAL, lw=2, label="Full-window linear clock"
        )
        ppm = 1e6 * (period / nominal - 1)
        stretch.plot(
            time,
            [ppm, ppm],
            color=render.TEAL,
            lw=2,
            label=f"Linear period {period * 1e6:.5f} µs ({ppm:+.3f} ppm)",
        )
    quadratic = quadratic_stretch(observations)
    if quadratic is not None:
        time, fitted, ppm, ppm_rate = quadratic
        arrival.plot(
            time,
            fitted - delay_ref,
            "--",
            lw=1.5,
            color=render.ORANGE,
            label="Quadratic timing fit",
        )
        stretch.plot(
            time,
            ppm,
            "--",
            lw=1.8,
            color=render.ORANGE,
            label=f"Quadratic fit, stretch changes {ppm_rate:+.3f} ppm/s",
        )
    else:
        stretch.text(
            0.02,
            0.48,
            "Insufficient preamble coverage for a quadratic fit.",
            transform=stretch.transAxes,
            fontsize=9,
        )
    arrival.set_ylabel("Arrival drift (µs)")
    stretch.set_ylabel("Frame stretch (ppm)")


def quadratic_stretch(observations):
    model = observations["quadratic"]
    if model is None:
        return None
    k = observations["k"]
    nominal = observations["nominal_period_s"]
    grid = np.linspace(min(k) * nominal, max(k) * nominal, 100)
    centered = grid - model["reference_s"]
    coef = model["coefficients"]
    delay_us = np.polynomial.polynomial.polyval(centered, coef)
    return grid + delay_us * 1e-6, delay_us, coef[1] + 2 * coef[2] * centered, 2 * coef[2]


def _apparent_doppler(ax, observations, source):
    """Geometric equivalent referenced to the incoming RF at the center of the science band."""
    quadratic = quadratic_stretch(observations)
    ax.set_ylabel("Apparent Doppler (kHz)")
    if quadratic is None or not source.get("center_hz"):
        ax.text(0.02, 0.48, "Insufficient timing or tuning evidence.", transform=ax.transAxes)
        return
    time, _, ppm, _ = quadratic
    rf = STARLINK_LNB_LO_HZ + source["center_hz"]
    # The arrival period scales by (1+stretch), and frequency scales by its reciprocal.
    shift_khz = -(rf / 1000) * ppm / (1e6 + ppm)
    ax.plot(
        time,
        shift_khz,
        "--",
        color=render.ORANGE,
        lw=1.8,
        label=f"From frame stretch at {rf / 1e9:.5f} GHz RF",
    )


def _figure(synchronization, source, field, fine_clocks=None):
    tracks = synchronization.get("tracks", [])
    duration = source.get("duration_s")
    rate = source["sample_rate_hz"]
    if duration is None:
        duration = (source["end_sample_sequence"] - source["first_sample_sequence"]) / rate
    name = Path(source.get("path", "")).name
    label = f"{name}  ·  Channel {source.get('channel', '?')}  ·  {duration * 1000:g} ms"
    title = "Carrier offset and Doppler" if field == "carrier" else "Frame arrival and stretch"
    if not tracks:
        count = synchronization.get("seed_count", 0)
        return render._empty(
            title,
            f"{label}\n{count} blind preamble candidates. "
            "No periodic frame clock passed acquisition.",
        )
    rows = 3 if field == "carrier" else 2
    fig = Figure(figsize=(10.2, 1.45 + 2.05 * rows * len(tracks)), layout="constrained")
    note = (
        "Received CFO includes satellite Doppler and oscillator offsets. "
        "The receiver applies the opposite sign for correction.\n"
        "Apparent Doppler assumes all frame stretch comes from propagation. "
        "Sample-clock and transmit-clock errors also affect it."
        if field == "carrier"
        else "Positive stretch is a longer received frame period. "
        "The quadratic curve describes the observed blind preamble span."
    )
    fig.suptitle(f"{title}\n{label}", fontsize=14, fontweight="bold")
    axes = fig.subplots(rows * len(tracks), 1, squeeze=False)[:, 0]
    for i, track in enumerate(tracks):
        panels = axes[rows * i : rows * (i + 1)]
        obs = clock_observations(track, source)
        count = len(obs["k"])
        panels[0].set_title(
            f"Clock {i + 1}  ·  {count} measured preamble pairs",
            loc="left",
            fontsize=10,
            fontweight="bold",
        )
        if field == "carrier":
            measured = fine_clocks[i]["slots"] if fine_clocks is not None else ()
            _carrier(track, obs, panels[:2], duration, rate, measured)
            _apparent_doppler(panels[2], obs, source)
        else:
            _stretch(track, obs, panels[:2], duration, rate)
        for ax in panels:
            ax.set_xlim(0, duration)
            ax.grid(axis="y", alpha=0.22)
            ax.spines[["top", "right"]].set_visible(False)
            if ax.get_legend_handles_labels()[0]:
                ax.legend(loc="best", frameon=False, fontsize=8)
    fig.supxlabel(f"Time in recording (s)\n{note}", fontsize=9)
    return fig


def render_clock_curves(synchronization, source, output_dir, *, diagnostics=None):
    """Write both PNGs into the analysis output directory; no IQ reread or RF access."""
    fine_clocks = None
    if diagnostics is not None:
        fine_clocks = diagnostics["clocks"]
        count = len(synchronization.get("tracks", []))
        if (
            diagnostics["recording"] != Path(source["path"]).name
            or diagnostics["source_capture_sha256"] != source["manifest_sha256"]
            or [c["clock"] for c in fine_clocks] != list(range(1, count + 1))
        ):
            raise ValueError("CFO diagnostics do not match the recording and clock inventory")
    for field, name in FILES.items():
        _figure(synchronization, source, field, fine_clocks).savefig(
            Path(output_dir) / name, dpi=145
        )
    return dict(FILES)
