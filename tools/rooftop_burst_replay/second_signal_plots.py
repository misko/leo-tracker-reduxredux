"""Render per-clock visibility, held model comparisons and qualified orbital references."""

import numpy as np
from matplotlib.colors import ListedColormap
from matplotlib.figure import Figure
from matplotlib.patches import Patch

from . import render

ORDERS = ("linear", "quadratic", "cubic")
ORDER_COLORS = ("#3a628e", "#007869", "#bd6528")
COLORS = dict(present="#a3d7c3", transition_or_sparse="#f1cb88", no_nearby_evidence="#dce1e6")
STATE_NAMES = ("Nearby signal", "Sparse or changing", "No nearby evidence")


def _message(ax, message):
    ax.text(
        0.5, 0.5, message, ha="center", va="center", transform=ax.transAxes, fontsize=10, wrap=True
    )


def _empty(report, title):
    return render._empty(
        title,
        f"{report['recording']}  ·  Channel {report['channel']}\n"
        f"{report['seed_count']} blind preamble candidates. "
        "No periodic frame clock passed acquisition.\n"
        "Per-frame visibility, motion and carrier drift require an acquired clock.",
    )


def _visibility(report):
    clocks = report["clocks"]
    if not clocks:
        return _empty(report, "Signal visibility over one second")
    fig = Figure(figsize=(10.8, 1.9 + 2.6 * len(clocks)), layout="constrained")
    axes = fig.subplots(len(clocks), 1, squeeze=False)[:, 0]
    fig.suptitle(
        f"Signal visibility over one second\n{report['recording']}  ·  Channel {report['channel']}",
        fontsize=14,
        fontweight="bold",
    )
    for ax, clock in zip(axes, clocks, strict=True):
        rows = clock["slots"]
        states = list(COLORS)
        times = np.asarray([r["time_s"] for r in rows]) * 1000
        scores = np.array([r["target_score"] for r in rows], dtype=float)
        controls = np.array([r["control_score"] for r in rows], dtype=float)
        blind = np.array(["delay_ns" in r for r in rows])
        accepted = np.array([r["published_pass"] for r in rows])
        color = np.asarray([states.index(r["visibility"]) for r in rows])
        # Map the strip to actual frame-center times, retaining leading and trailing silence.
        edges = np.r_[times[0] - 2 / 3, (times[:-1] + times[1:]) / 2, times[-1] + 2 / 3]
        ax.pcolormesh(
            edges,
            [-0.21, -0.07],
            color[None, :],
            cmap=ListedColormap(list(COLORS.values())),
            vmin=0,
            vmax=2,
            shading="flat",
        )
        ax.scatter(times, scores, s=5, lw=0, alpha=0.58, color=render.TEAL, label="Held target")
        xx, yy = [], []
        for i in range(0, len(rows), 10):
            values = controls[i : i + 10]
            if np.isfinite(values).any():
                xx.append(times[i : i + 10].mean())
                yy.append(np.nanmedian(values))
        ax.plot(xx, yy, lw=1.5, color="#485567", label="Median displaced controls")
        ax.axhline(0.70, color="#785e49", ls="--", lw=0.9, label="Sum gate")
        ax.set(
            xlim=(0, 1000),
            ylim=(-0.23, max(1.32, 0.05 + scores.max(initial=0, where=np.isfinite(scores)))),
            xlabel="Time in recording (ms)",
            ylabel="PSS + SSS score",
        )
        ax.set_title(
            f"Clock {clock['clock']}  ·  {accepted.sum()}/{len(rows)} published starts"
            f"  ·  {blind.sum()} strict independent anchors"
            f"  ·  {(color == 0).sum()} slots with nearby signal",
            loc="left",
            fontsize=10,
        )
        ax.spines[["top", "right"]].set_visible(False)
    handles, labels = axes[0].get_legend_handles_labels()
    patches = [Patch(facecolor=c) for c in COLORS.values()]
    fig.legend(
        handles + patches,
        labels + list(STATE_NAMES),
        loc="outside lower center",
        ncol=3,
        fontsize=9,
        frameon=False,
    )
    return fig


def _trace(ax, clock, keys):
    timing = keys == ("delay_ns",)
    rows = clock["slots"]
    primary = clock["fields"][keys[-1]]
    ordinate = "Arrival residual (ns)" if timing else "Relative received CFO (kHz)"
    ax.set(xlabel="Time in recording (s)", ylabel=ordinate, xlim=(0, 1))
    ax.set_title(
        "Preamble arrival relative to its linear fit"
        if timing
        else "Carrier relative to the median observed offset",
        loc="left",
        fontsize=10,
    )
    if not primary["orders"] and not any(k in r for r in rows for k in keys):
        return _message(ax, "Insufficient independent observations")
    if timing and not primary["orders"]:
        return _message(ax, "Too few random-fold anchors for a timing comparison")
    line = np.array(primary["orders"]["linear"]["coefficients"]) if timing else None
    median = (
        np.median([r[keys[-1]] for r in rows if keys[-1] in r])
        if primary["measured"]
        else (np.median([r[keys[0]] for r in rows if keys[0] in r]))
    )

    def baseline(t):
        return np.polynomial.polynomial.polyval((t - 0.5) / 0.5, line) if timing else median

    for key in keys:
        points = [r for r in rows if key in r]
        t = np.array([r["time_s"] for r in points])
        y = np.array([r[key] for r in points])
        name, color = {
            "delay_ns": ("Measured arrival", "#657484"),
            "preamble_khz": ("Preamble", "#a3adba"),
            "prefix_khz": ("Cyclic prefix", "#426b80"),
        }[key]
        ax.scatter(t, y - baseline(t), color=color, s=5, lw=0, alpha=0.32, label=name)
    if primary["orders"]:
        grid = np.linspace(*primary["span_s"], 100)
        for name, color in zip(ORDERS, ORDER_COLORS, strict=True):
            values = np.polynomial.polynomial.polyval(
                (grid - 0.5) / 0.5, primary["orders"][name]["coefficients"]
            )
            ax.plot(grid, values - baseline(grid), color=color, lw=1.4, label=name.capitalize())
    ax.legend(fontsize=7, frameon=False, ncols=3)


def _order_axis(ax):
    ax.set_xticks([1, 2, 3], [o.capitalize() for o in ORDERS])
    ax.set_xlim(0.65, 3.35)


def _score_panel(ax, clock):
    ax.set_title("Prediction error on random held-out frames", loc="left", fontsize=10)
    ax.set_ylabel("Mean absolute error / linear error")
    _order_axis(ax)
    for key, label, unit, color in (
        ("delay_ns", "Arrival", "ns", render.BLUE),
        ("preamble_khz", "Preamble", "kHz", render.GREY),
        ("prefix_khz", "Prefix", "kHz", render.TEAL),
    ):
        fits = clock["fields"][key]["orders"]
        if not fits or fits["linear"]["held_mae"] <= 0:
            continue
        errors = np.array([fits[name]["held_mae"] for name in ORDERS])
        ax.plot(
            [1, 2, 3],
            errors / errors[0],
            "o-",
            color=color,
            label=f"{label}  ·  linear {errors[0]:.2f} {unit}",
        )
    if ax.lines:
        ax.legend(fontsize=8, frameon=False)
    else:
        _message(ax, "Too few matched held observations")


def _agreement(ax, motion):
    ax.set_title("X/Y bit-sign agreement on held frames", loc="left", fontsize=10)
    ax.set_ylabel("Agreement (%)  ·  bits 20–36")
    _order_axis(ax)
    labels = ("joint129_agreement", "sss17_agreement")
    for axis, color in (("X", render.TEAL), ("Y", render.BLUE)):
        models = motion.get("axes", {}).get(axis, {})
        for key, style in zip(labels, ("o-", "x--"), strict=True):
            rates = [models.get(d, {}).get(key) for d in ORDERS]
            if any(x is not None for x in rates):
                ax.plot(
                    [1, 2, 3],
                    100 * np.asarray(rates, dtype=float),
                    style,
                    color=color,
                    label=f"{axis} · {'joint 129' if key == labels[0] else 'SSS 17'}",
                )
    if ax.lines:
        ax.legend(fontsize=8, ncols=2, frameon=False)
    else:
        _message(ax, motion.get("reason", "Insufficient matched coordinate signs"))


def _drift(ax, clock, orbital):
    ax.set_title("Received frequency drift at 0.500 s", loc="left", fontsize=10)
    ax.set_ylabel("Midpoint slope (kHz/s)")
    _order_axis(ax)
    for key, offset, color, label in (
        ("preamble_khz", -0.05, render.GREY, "Preamble"),
        ("prefix_khz", 0.05, render.TEAL, "Cyclic prefix"),
    ):
        for i, order in enumerate(ORDERS, 1):
            fit = clock["fields"][key]["orders"].get(order, {})
            val = fit.get("midpoint_slope")
            if val is None:
                continue
            x = i + offset
            if fit["slope_95"] is not None:
                ax.vlines(x, *fit["slope_95"], color=color, lw=1.8)
            ax.plot(x, val, "o", ms=5, color=color, label=label if i == 1 else None)
    if orbital:
        ax.axhline(
            orbital["drift_khz_s"], ls="--", lw=1.3, color=render.ORANGE, label="Orbital prediction"
        )
    if ax.lines:
        ax.legend(fontsize=8, frameon=False, ncols=2)
    else:
        _message(ax, "Insufficient signal on both sides of midpoint")


def _velocity(ax, motion, orbital):
    fits = motion.get("axes", {})
    quantity = "RF minus orbital prediction" if orbital else "RF midpoint component"
    ax.set_title(f"Earth-fixed X/Y velocity  ·  {quantity}", loc="left", fontsize=10)
    ax.set_ylabel("Velocity difference (m/s)" if orbital else "Velocity (m/s)")
    _order_axis(ax)
    for axis, color in (("X", render.TEAL), ("Y", render.BLUE)):
        values = []
        for degree in ORDERS:
            row = fits.get(axis, {}).get(degree, {})
            v = row.get("velocity_mps")
            values.append(v - orbital[f"v{axis.lower()}_mps"] if orbital and v is not None else v)
            if not row.get("quality_passes"):
                values[-1] = None
        if any(x is not None for x in values):
            ax.plot([1, 2, 3], np.asarray(values, dtype=float), "o-", color=color, label=axis)
    if ax.lines:
        if orbital:
            ax.axhline(0, lw=0.7, color=render.GREY)
        ax.legend(fontsize=8, frameon=False)
    else:
        _message(ax, "No quality-qualified midpoint X/Y velocities")


def _models(report):
    clocks = report["clocks"]
    if not clocks:
        return _empty(report, "Carrier drift, frame timing and X/Y motion")
    fig = Figure(figsize=(11.7, 1 + 8.5 * len(clocks)), layout="constrained")
    fig.suptitle(
        f"Carrier drift, frame timing and X/Y motion\n"
        f"{report['recording']}  ·  Channel {report['channel']}",
        fontsize=15,
        fontweight="bold",
    )
    for subfig, clock in zip(
        fig.subfigures(len(clocks), 1, squeeze=False)[:, 0], clocks, strict=True
    ):
        ref = clock["orbit"]
        if ref["status"] in ("id_confirmed", "position_candidate"):
            label = (
                "ID-confirmed" if ref["status"] == "id_confirmed" else "Position-selected candidate"
            )
            association = f"{label}  ·  {ref['name']}  ·  NORAD {ref['norad']}"
            if "midpoint_time_uncertainty_s" in ref:
                association += f"  ·  RF epoch ±{ref['midpoint_time_uncertainty_s']:.2f} s"
            orbital = ref
        else:
            association = ref.get("reason", "No causal orbit association")
            orbital = None
        cp = [r for r in clock["slots"] if "prefix_khz" in r]
        overlaps = sum(r["overlaps_other_clock"] for r in cp)
        subfig.suptitle(
            f"Clock {clock['clock']}  ·  {association}\n"
            f"{len(cp)} qualified prefix measurements, {overlaps} overlap a different clock",
            fontsize=10,
        )
        axes = subfig.subplots(3, 2)
        _trace(axes[0, 0], clock, ("delay_ns",))
        _trace(axes[0, 1], clock, ("preamble_khz", "prefix_khz"))
        _score_panel(axes[1, 0], clock)
        _agreement(axes[1, 1], clock["motion"])
        _drift(axes[2, 0], clock, orbital)
        _velocity(axes[2, 1], clock["motion"], orbital)
        for ax in axes.flat:
            ax.grid(axis="y", alpha=0.18)
            ax.spines[["top", "right"]].set_visible(False)
    fig.supxlabel(
        "Drift bars show 95% block-bootstrap intervals when supported. "
        "Coordinate velocities are Earth-fixed. Full speed also requires Z velocity.",
        fontsize=9,
    )
    return fig


def _curvature(report):
    clocks = report["clocks"]
    if not clocks:
        return _empty(report, "Frame-clock curvature and the visible fleet")
    fig = Figure(figsize=(10, 4.2 + 0.35 * len(clocks)), layout="constrained")
    fleet, measured = fig.subplots(2, 1, sharex=True, height_ratios=(2, 1))
    fig.suptitle(
        f"Frame-clock curvature and the visible fleet\n"
        f"{report['recording']}  ·  Channel {report['channel']}",
        fontweight="bold",
        fontsize=14,
    )
    hist = next(
        (
            c["orbit"]["fleet_range_accel_histogram"]
            for c in clocks
            if c["orbit"].get("fleet_range_accel_histogram")
        ),
        None,
    )
    if hist and hist["visible"]:
        fleet.stairs(hist["counts"], hist["edges_mps2"], fill=True, alpha=0.75, color=render.BLUE)
        fleet.set_title(
            f"{hist['visible']} visible causal TLE predictions at the midpoint  ·  "
            f"range {hist['min_mps2']:.2f} to {hist['max_mps2']:.2f} m/s²",
            loc="left",
            fontsize=10,
        )
    else:
        _message(fleet, "Visible-fleet acceleration distribution unavailable")
    fleet.set_ylabel("Visible satellites")
    measured.set_yticks(range(len(clocks)), [f"Clock {c['clock']}" for c in clocks])
    measured.set_ylim(-0.7, len(clocks) - 0.3)
    # Convert arrival-delay curvature from ns/s² to its range-acceleration equivalent.
    meters_per_ns = 0.299792458
    for y, clock in enumerate(clocks):
        fit = clock["fields"]["delay_ns"]["orders"].get("quadratic", {})
        curvature = fit.get("midpoint_curvature")
        if curvature is None:
            measured.text(
                0.5,
                y,
                "Insufficient timing support at 0.500 s",
                ha="center",
                va="center",
                transform=measured.get_yaxis_transform(),
            )
            continue
        point = curvature * meters_per_ns
        if fit["curvature_95"] is not None:
            measured.hlines(
                y, *(np.array(fit["curvature_95"]) * meters_per_ns), color=render.TEAL, lw=2
            )
        measured.plot(point, y, "o", color=render.TEAL)
        measured.annotate(
            f"{point:+.1f}",
            (point, y),
            xytext=(0, 6),
            textcoords="offset points",
            ha="center",
            va="bottom",
            fontsize=8,
        )
    measured.set_title(
        "Quadratic frame-arrival curvature × speed of light  ·  95% block intervals when supported",
        loc="left",
        fontsize=10,
    )
    measured.set_xlabel("Line-of-sight range acceleration (m/s²)")
    fig.supxlabel(
        "The frame measurement assumes all delay curvature is propagation. "
        "Receiver and satellite clocks also contribute.",
        fontsize=9,
    )
    for ax in (fleet, measured):
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="x", alpha=0.18)
    return fig


def publish(report, output):
    for name, figure in (
        ("models-and-orbit.png", _models),
        ("signal-visibility.png", _visibility),
        ("curvature-vs-fleet.png", _curvature),
    ):
        figure(report).savefig(output / name, dpi=145)
