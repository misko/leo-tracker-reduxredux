"""Per-scan RF carrier, line-of-sight acceleration, paired velocity change and support."""

import numpy as np
from matplotlib.figure import Figure

from .render import BLUE, ORANGE, TEAL, _empty

SENSORS = (("preamble", "Preamble", BLUE), ("cyclic_prefix", "Cyclic prefix", TEAL))
ESTIMATES = (
    *SENSORS,
    ("frame_stretch", "Frame timing¹", "#80567d"),
    ("consensus", "Combined", "#242f3d"),
    ("tle", "Causal TLE", ORANGE),
)


def _note(ax, message):
    ax.set_axis_off()
    ax.text(
        0.5,
        0.48,
        message,
        transform=ax.transAxes,
        ha="center",
        va="center",
        fontsize=10,
        color="#465466",
        wrap=True,
    )


def _reason(section):
    return str(section.get("reason") or section.get("status") or "Unavailable").replace("_", " ")


def _points(ax, section, suffix, unit):
    """Leave absent measurements off the value axis; zero remains a valid measurement."""
    method = section.get("method")
    summary = {"median_of_three": "Median of three", "preamble_fallback": "Preamble fallback"}
    points = [
        (
            summary.get(method, label) if key == "consensus" else label,
            color,
            section.get(f"{key}_{suffix}"),
        )
        for key, label, color in ESTIMATES
    ]
    points = [(label, color, value) for label, color, value in points if value is not None]
    if not points:
        return _note(ax, _reason(section))
    for i, (name, color, value) in enumerate(points):
        ax.plot(value, i, marker="D" if name == "Causal TLE" else "o", ms=6, color=color)
        ax.annotate(
            f"{value:+,.1f}",
            (value, i),
            xytext=(7, 0),
            va="center",
            textcoords="offset points",
            fontsize=9,
        )
    ax.set_yticks(range(len(points)), [name for name, _, _ in points])
    ax.set_ylim(len(points) - 0.45, -0.55)
    lo, hi = ax.get_xlim()
    ax.set_xlim(lo, hi + 0.27 * (hi - lo))
    ax.set_xlabel(unit)
    ax.grid(axis="x", alpha=0.17)


def _timeline(ax, ylabel):
    ax.set(xlim=(0, 1), xlabel="Elapsed time (s)", ylabel=ylabel)
    ax.grid(axis="y", alpha=0.14)


def _rows(native, key):
    selected = [r for r in native["slots"] if r.get(key) is not None]
    return np.array([r["time_s"] for r in selected]), np.array([r[key] for r in selected])


def _carrier(axes, native, metric):
    ax, right = axes
    ax.set_title("Received carrier offset", loc="left", fontsize=10)
    _timeline(ax, "Received CFO (kHz)")
    for (_, label, color), key in zip(SENSORS, ("preamble_khz", "prefix_khz"), strict=True):
        t, v = _rows(native, key)
        if not len(t):
            continue
        ax.scatter(t, v, lw=0, s=8, alpha=0.40, color=color, label=f"{label}  ({len(t)})")
        field = native["fields"][key]
        order = field["orders"].get("linear")
        if order:
            ts = np.asarray(field["span_s"])
            ax.plot(
                ts,
                np.polynomial.polynomial.polyval((ts - 0.5) / 0.5, order["coefficients"]),
                color=color,
                lw=1.5,
            )
    if ax.collections:
        ax.legend(frameon=False, fontsize=8, ncols=2)
    else:
        _note(ax, "No accepted carrier observations")
    absolute = metric["absolute"]
    donor = absolute.get("donor_recording")
    title = "Absolute radial velocity at 0.5 s"
    right.set_title(
        title + (f"\nCalibration from {donor}" if donor else ""), loc="left", fontsize=10
    )
    _points(right, absolute, "mps", "Radial velocity (m/s, positive receding)")
    if not donor and any(absolute.get(f"{s}_mps") is not None for s in ("tle", "frame_stretch")):
        right.set_xlabel("Radial velocity (m/s)  ·  no eligible carrier calibration")


def _acceleration(axes, native, metric):
    ax, right = axes
    ax.set_title("Frame arrivals relative to the midpoint tangent", loc="left", fontsize=10)
    t, delay = _rows(native, "delay_ns")
    q = native["fields"]["delay_ns"]["orders"].get("quadratic")
    if len(t) and q and q.get("midpoint_curvature") is not None:
        fit = q["coefficients"]
        z = (t - 0.5) / 0.5
        ax.scatter(
            t,
            delay - (fit[0] + fit[1] * z),
            s=7,
            alpha=0.36,
            lw=0,
            color="#637788",
            label=f"Measured arrival  ({len(t)})",
        )
        grid = np.linspace(t.min(), t.max(), 120)
        ax.plot(
            grid, fit[2] * ((grid - 0.5) / 0.5) ** 2, color="#80567d", label="Quadratic timing fit"
        )
        _timeline(ax, "Arrival residual (ns)")
        ax.legend(frameon=False, fontsize=8)
    else:
        _note(ax, "Quadratic timing fit unavailable at the midpoint")
    right.set_title("Acceleration at the recording midpoint", loc="left", fontsize=10)
    _points(right, metric["acceleration"], "mps2", "Radial acceleration (m/s²)")


def _change(axes, native, metric):
    ax, right = axes
    change = metric["change"]
    previous = change.get("previous_recording")
    dt = change.get("interval_s")
    ax.set_title("Two observations of the same spacecraft", loc="left", fontsize=10)
    ax.set_axis_off()
    if previous and dt is not None:
        lines = [
            f"Earlier   {previous}   ·   clock {change['previous_clock']}",
            f"Elapsed time between midpoints   {dt:.3f} s",
            "",
            "Estimate   " + change["method"].replace("_", " "),
        ]
        if change.get("reason"):
            lines.append(_reason(change))
        if change.get("reference_reason"):
            lines.append("TLE comparison unavailable")
        ax.text(
            0.01,
            0.84,
            "\n".join(lines),
            transform=ax.transAxes,
            va="top",
            fontsize=10,
            linespacing=1.65,
            wrap=True,
        )
    else:
        _note(ax, _reason(change))
    right.set_title("Later velocity minus earlier velocity", loc="left", fontsize=10)
    if not previous:
        _note(right, "Two matched observations required")
    else:
        _points(right, change, "mps", "Change in radial velocity (m/s)")


def _disagreement(axes, native, metric):
    ax, right = axes
    rows = [
        r
        for r in native["slots"]
        if r.get("preamble_khz") is not None and r.get("prefix_khz") is not None
    ]
    ax.set_title("Difference on the same frame", loc="left", fontsize=10)
    if rows:
        v = np.array([r["prefix_khz"] - r["preamble_khz"] for r in rows])
        ax.scatter([r["time_s"] for r in rows], v, s=9, lw=0, color=TEAL, alpha=0.50)
        ax.axhline(np.median(v), lw=1.25, color=BLUE, label=f"Median {np.median(v):+.2f} kHz")
        _timeline(ax, "Cyclic prefix − preamble (kHz)")
        ax.legend(frameon=False, fontsize=8)
    else:
        _note(ax, "No frames with both carrier measurements")
    right.set_title("Measurement support and method spread", loc="left", fontsize=10)
    right.set_axis_off()
    m = metric["measurements"]
    lines = [
        f"Preamble frames    {m['preamble']['samples']}      "
        f"Cyclic-prefix frames    {m['cyclic_prefix']['samples']}",
        f"Common frames    {len(rows)}      "
        f"Frame-timing anchors    {m['frame_stretch']['samples']}",
        "",
    ]
    for label, section, suffix, unit in (
        ("Velocity change", "change", "mps", "m/s"),
        ("Midpoint acceleration", "acceleration", "mps2", "m/s²"),
        ("Absolute velocity", "absolute", "mps", "m/s"),
    ):
        values = metric[section]
        n = sum(values.get(f"{k}_{suffix}") is not None for k, _, _ in ESTIMATES[:3])
        spread = values.get(f"spread_{suffix}")
        display = f"{spread:,.1f} {unit}" if spread is not None else "unavailable"
        lines.append(f"{label} spread    {display}    ({n}/3 methods)")
    right.text(
        0.005,
        0.93,
        "\n".join(lines),
        transform=right.transAxes,
        va="top",
        fontsize=10,
        linespacing=1.6,
    )


PANELS = (
    (
        "los-carrier.png",
        "Carrier offset and calibrated radial velocity",
        _carrier,
        "Received carrier offset includes transmitter and receiver oscillator offsets.  "
        "¹ Empirical frame-timing sign.",
    ),
    (
        "los-acceleration.png",
        "Line-of-sight acceleration within one second",
        _acceleration,
        "¹ Timing acceleration uses the reversed sign of measured frame-arrival curvature. "
        "Carrier estimates use frequency slope.",
    ),
    (
        "los-velocity-change.png",
        "Line-of-sight velocity change between sightings",
        _change,
        "¹ Frame timing uses the empirical sign. "
        "Positive change means radial velocity became more positive.",
    ),
    (
        "los-disagreement.png",
        "Doppler measurement agreement",
        _disagreement,
        "Method spread is the range across available RF estimates. "
        "Common frames supplied both carrier observations.",
    ),
)


def _figure(report, metrics, title, panel, footer):
    label = f"FULLSAMP05  ·  {report['recording']}  ·  channel {report['channel']}"
    native = {c["clock"]: c for c in report["clocks"]}
    clocks = metrics["clocks"]
    if not clocks:
        return _empty(title, f"{label}\nNo periodic frame clock passed acquisition.")
    fig = Figure(figsize=(12, 1.3 + 3.35 * len(clocks)), layout="constrained")
    fig.suptitle(f"{title}\n{label}", fontsize=14, weight="bold")
    subfigs = fig.subfigures(len(clocks), 1, squeeze=False)[:, 0]
    for sub, m in zip(subfigs, clocks, strict=True):
        association = str(m.get("association") or "unavailable").replace("_", " ")
        sat = m.get("name") or ""
        sub.suptitle(
            f"Clock {m['clock']}   ·   {sat + '   ·   ' if sat else ''}{association}",
            fontsize=11,
            weight="bold",
        )
        axes = sub.subplots(1, 2)
        panel(axes, native[m["clock"]], m)
        for ax in axes:
            ax.spines[["top", "right"]].set_visible(False)
    fig.supxlabel(footer, fontsize=9)
    return fig


def render(output, report, metrics):
    """Render each public diagnostic, including an explicit empty state."""
    for name, title, panel, footer in PANELS:
        fig = _figure(report, metrics, title, panel, footer)
        fig.savefig(output / name, dpi=125, metadata={"Title": f"{title} · {report['recording']}"})
        fig.clear()
