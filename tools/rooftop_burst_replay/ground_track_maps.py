"""Geographic views of the causal catalog forecast and conditional receiver fit for one clock."""

from datetime import UTC, datetime

import numpy as np
from matplotlib import patheffects
from matplotlib.colors import ListedColormap
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from scipy.spatial import ConvexHull

from .ground_map_geography import LocalMap, atlas, classify, local_background

TLE = "#006a78"
RF = "#ac521c"
TIMING = "#726087"
INK = "#192f3b"
BASE = ListedColormap(["#d9eaf0", "#eee9d9", "#c5dfeb"])
CONDITIONAL_RF = "RF X/Y + TLE-derived Z"


def map_line(lon, lat):
    """Open a new segment at each date-line crossing, keeping both boundary intersections."""
    xs, ys = [], []
    for x, y in zip(lon, lat, strict=True):
        if xs and abs(x - xs[-1]) > 180:
            boundary = 180 if xs[-1] > 0 else -180
            dx = (x - xs[-1] + 180) % 360 - 180
            if abs(dx) > 1e-12:
                fy = ys[-1] + (y - ys[-1]) * (boundary - xs[-1]) / dx
                xs.extend((boundary, np.nan, -boundary))
                ys.extend((fy, np.nan, fy))
            else:
                xs.append(np.nan)
                ys.append(np.nan)
        xs.append(x)
        ys.append(y)
    return np.asarray(xs), np.asarray(ys)


def coordinates(track):
    return np.asarray(track["longitude_deg"]), np.asarray(track["latitude_deg"])


def midpoint(track, time):
    lon, lat = coordinates(track)
    ts = (np.asarray(track["utc_ns"], dtype=np.int64) - time) / 1e9
    center = np.interp(0, ts, np.unwrap(np.deg2rad(lon)))
    return (np.rad2deg(center) + 180) % 360 - 180, float(np.interp(0, ts, lat))


def utc(ns):
    return datetime.fromtimestamp(ns / 1e9, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")


def identity(row):
    evidence = (
        "ID-linked catalog object"
        if row["status"] == "id_confirmed"
        else "Position-only catalog candidate"
    )
    return f"{row['name']}  ·  NORAD {row['norad']}  ·  {evidence}"


def same_scale(ax):
    ax.set_aspect("equal", adjustable="box")
    ax.tick_params(labelsize=8, colors=INK, length=3)
    for spine in ax.spines.values():
        spine.set_color("#92a2a6")


def title(fig, text, row, recording):
    fig.text(0.065, 0.951, text, fontsize=18, fontweight="bold", color=INK)
    fig.text(0.065, 0.908, identity(row), fontsize=11, color=INK)
    fig.text(
        0.065,
        0.873,
        f"{recording}  ·  Clock {row['clock']}  ·  "
        f"Capture midpoint {utc(row['midpoint_utc_ns'])} UTC",
        fontsize=9.5,
        color="#435560",
    )


def footer(fig, row):
    tle = row["tle"]
    fig.text(
        0.065,
        0.047,
        f"Causal TLE epoch {utc(tle['element_epoch_utc_ns'])} UTC  ·  "
        f"Catalog collected {utc(tle['collected_utc_ns'])} UTC",
        fontsize=8,
        color=INK,
    )
    fig.text(
        0.065,
        0.021,
        "WGS84 surface subpoints  ·  Offline Natural Earth land and major lakes, 1:10 million  ·  "
        "Shorelines are generalized.",
        fontsize=8,
        color="#56666e",
    )


def direction(ax, point1, point2, color):
    ax.annotate(
        "",
        xy=point2,
        xytext=point1,
        zorder=6,
        arrowprops=dict(arrowstyle="-|>", lw=1.7, color=color, mutation_scale=14),
    )


def global_map(row, recording):
    fig = Figure(figsize=(10, 6.3))
    title(fig, "Ground track over one revolution", row, recording)
    ax = fig.add_axes([0.07, 0.18, 0.86, 0.62])
    ax.imshow(
        atlas()["world"],
        origin="upper",
        extent=(-180, 180, -90, 90),
        cmap=BASE,
        vmin=0,
        vmax=2,
        interpolation="nearest",
        aspect="auto",
    )
    lon, lat = coordinates(row["orbit"])
    (g,) = ax.plot(*map_line(lon, lat), color=TLE, lw=1.8, label="Causal TLE")
    g.set_path_effects(
        [patheffects.Stroke(linewidth=3.1, foreground="white"), patheffects.Normal()]
    )
    # Choose an arrow a short interval ahead of the scan, away from a map seam.
    t = np.asarray(row["orbit"]["utc_ns"])
    start_i = min(len(t) - 2, np.searchsorted(t, row["midpoint_utc_ns"]) + len(t) // 12)
    for i in range(max(0, start_i), len(t) - 1):
        j = min(i + max(1, len(t) // 70), len(t) - 1)
        if np.hypot(lon[j] - lon[i], lat[j] - lat[i]) > 0.8 and abs(lon[j] - lon[i]) < 20:
            direction(ax, (lon[i], lat[i]), (lon[j], lat[j]), TLE)
            break
    for index, label, offset in ((0, "−½ orbit", -15), (-1, "+½ orbit", 9)):
        ax.plot(lon[index], lat[index], ls="", marker="o", ms=3, color=TLE)
        ax.annotate(
            label,
            (lon[index], lat[index]),
            (0, offset),
            textcoords="offset points",
            fontsize=8,
            ha="center",
            color=INK,
        )
    science = row["science"]
    ax.plot(*map_line(*coordinates(science)), color=TLE, lw=4)
    m = midpoint(science, row["midpoint_utc_ns"])
    dot = ax.scatter(
        *m, s=74, facecolor=TLE, edgecolor="white", lw=1.3, zorder=8, label="Capture midpoint"
    )
    handles = [g, dot]
    rf = row.get("rf", {})
    if rf.get("status") == "conditional_xy":
        ax.plot(*map_line(*coordinates(rf["science"])), color=RF, lw=2.1, ls="--")
        handles.append(
            ax.scatter(
                *midpoint(rf["science"], row["midpoint_utc_ns"]),
                marker="x",
                s=55,
                color=RF,
                lw=1.7,
                zorder=9,
                label=CONDITIONAL_RF,
            )
        )
    ax.grid(color="#50646c", lw=0.45, alpha=0.32)
    ax.set(
        xticks=np.arange(-180, 181, 60),
        yticks=np.arange(-60, 61, 30),
        xlim=(-180, 180),
        ylim=(-90, 90),
        xlabel="Longitude (°)",
        ylabel="Latitude (°)",
    )
    same_scale(ax)
    fig.legend(
        handles=handles,
        loc="lower center",
        bbox_to_anchor=(0.5, 0.079),
        ncol=len(handles),
        frameon=False,
        fontsize=9,
    )
    footer(fig, row)
    return fig


def track_square(*tracks):
    """Enclose every visible nominal track point with 18% per-side padding; 1 km minimum."""
    points = np.vstack(tracks)
    points = points[np.isfinite(points).all(axis=1)]
    low, high = points.min(axis=0), points.max(axis=0)
    return (low + high) / 2, max(0.5, float(np.max(high - low)) * 0.68)


def fold_envelope(points):
    """Observed hull before viewport cropping. Collinear fits retain their line support."""
    if len(points) == 0 or not np.isfinite(points).all():
        return "unavailable", np.empty((0, 2)), None
    points = np.unique(points, axis=0)
    span = np.ptp(points, axis=0)
    if len(points) == 1:
        return "point", points, span
    centered = points - points.mean(axis=0)
    _, size, axes = np.linalg.svd(centered, full_matrices=False)
    if len(size) < 2 or size[1] <= max(size[0] * 1e-8, 1e-12):
        along = centered @ axes[0]
        return "line", points[[np.argmin(along), np.argmax(along)]], span
    return "area", points[ConvexHull(centered).vertices], span


def span_label(span_km):
    if span_km is None:
        return "Fold footprint unavailable"
    units = (("km", 1.0), ("m", 1e3), ("cm", 1e5), ("mm", 1e6))
    for name, scale in units:
        if max(span_km) * scale >= 1 or name == "mm":
            e, n = span_km * scale
            return f"Fold span E × N  {e:.2g} × {n:.2g} {name}"


def detail_inset(fig, fold, kind, hull, span):
    """Show the actual fold area at its own labeled scale when it is too small or off the map."""
    if span is None or not len(fold):
        return
    ax = fig.add_axes([0.793, 0.205, 0.161, 0.25])
    ax.set_title("RF midpoint fits", fontsize=10, weight="bold", loc="left")
    center = fold.mean(axis=0)
    width = max(span)
    unit, factor = ("km", 1.0) if width >= 1 else ("m", 1e3) if width >= 0.001 else ("cm", 1e5)
    half = max(width * factor * 0.70, 0.05)
    p = (fold - center) * factor
    boundary = (hull - center) * factor
    if kind == "area":
        ax.fill(*boundary.T, facecolor=RF, edgecolor=RF, alpha=0.28)
    elif kind == "line":
        ax.plot(*boundary.T, color=RF, lw=2, alpha=0.55)
    ax.scatter(*p.T, s=15, facecolor="none", edgecolor=RF, lw=1, zorder=3)
    ax.set(
        xlim=(-half, half),
        ylim=(-half, half),
        xlabel=f"East of fit mean ({unit})",
        ylabel=f"North ({unit})",
    )
    ax.tick_params(labelsize=7)
    ax.grid(alpha=0.25)
    ax.set_aspect("equal", adjustable="box")


def historical_area(points, radius_m):
    """Planar envelope of a peer-discrepancy disk swept along the supplied ground points."""
    if not np.isfinite(points).all() or not np.isfinite(radius_m) or radius_m < 0:
        return None
    angle = np.linspace(0, 2 * np.pi, 97)[:-1]
    circle = np.stack((np.cos(angle), np.sin(angle)), axis=1) * radius_m / 1000.0
    kind, vertices, _ = fold_envelope((points[:, None, :] + circle[None, :, :]).reshape((-1, 2)))
    return vertices if kind == "area" else None


def elevation_panel(fig, evidence):
    """Plot absolute geometric angles with their actual station-height provenance."""
    fraction = 0.21
    width, height = fig.get_size_inches()
    fig.set_size_inches(width, height / (1 - fraction))
    for ax in fig.axes:
        x, y, w, h = ax.get_position(original=True).bounds
        ax.set_position((x, fraction + y * (1 - fraction), w, h * (1 - fraction)))
    for item in fig.texts:
        x, y = item.get_position()
        item.set_position((x, fraction + y * (1 - fraction)))
    actual = evidence.get("status") == "available"
    series = evidence if actual else evidence.get("reference_surface", {})
    if series.get("status") != "available":
        fig.text(0.10, 0.15, "Elevation unavailable", weight="bold", color=INK)
        fig.text(
            0.10, 0.115, evidence.get("reason", "Station-height geometry unavailable."), color=INK
        )
        return
    ax = fig.add_axes([0.10, 0.115, 0.48, 0.125])
    ax.set_title("Elevation during capture", loc="left", weight="bold", fontsize=11)
    for key, label, color, style in (
        ("tle_deg", "Causal TLE", TLE, "-"),
        ("rf_conditional_deg", CONDITIONAL_RF, RF, "--"),
        ("rf_independent_deg", "Independent RF X/Y/Z", "#564599", ":"),
    ):
        if key in series:
            ax.plot(
                series["elapsed_s"], series[key], color=color, linestyle=style, lw=2, label=label
            )
    ax.set(
        xlabel="Time from start of science interval (s)",
        ylabel="Elevation (°)",
        xlim=(series["elapsed_s"][0], series["elapsed_s"][-1]),
    )
    ax.ticklabel_format(useOffset=False, style="plain", axis="y")
    ax.tick_params(labelsize=8)
    ax.grid(color="#587482", alpha=0.26, lw=0.6)
    ax.legend(loc="upper left", bbox_to_anchor=(1.10, 1.04), frameon=False, fontsize=9)
    note = (
        "Station geometric horizon at the recorded height."
        if actual
        else "0 m WGS84 ellipsoid reference at station coordinates.\nRoof height unknown."
    )
    fig.text(0.64, 0.123, note, color=INK, fontsize=9, linespacing=1.45)


def local_map(row, recording):
    science = row["science"]
    lon, lat = midpoint(science, row["midpoint_utc_ns"])
    local = LocalMap(lon, lat)

    def projected(track):
        return local.project(*coordinates(track))

    rf = row.get("rf", {})
    xy = projected(science)
    rxy = projected(rf["science"]) if rf.get("status") == "conditional_xy" else np.empty((0, 2))
    center, half = track_square(xy, rxy)
    limits = np.column_stack((center - half, center + half))

    def inside(point):
        return bool(np.isfinite(point).all() and np.all(abs(point - center) <= half))

    fig = Figure(figsize=(13.2, 7.5))
    title(fig, f"Capture ground tracks  ·  {2 * half:.1f} km × {2 * half:.1f} km", row, recording)
    ax = fig.add_axes([0.06, 0.16, 0.39, 0.64])
    side = fig.add_axes([0.49, 0.11, 0.27, 0.69])
    side.axis("off")
    raster = local_background(local, half_width_km=half, center_km=center)
    ax.imshow(
        raster,
        origin="lower",
        extent=limits.ravel(),
        cmap=BASE,
        vmin=0,
        vmax=2,
        interpolation="nearest",
    )
    ax.set(
        xlim=limits[0],
        ylim=limits[1],
        xlabel="East from catalog midpoint (km)",
        ylabel="North from catalog midpoint (km)",
    )
    ax.grid(color="#587482", alpha=0.30, lw=0.55)
    same_scale(ax)

    agreement = row.get("tle_agreement", {})
    empirical = agreement.get("status") == "available"
    areas = []
    if row.get("time_bounds"):
        time_xy = projected(row["time_bounds"])
        if empirical:
            outer = row.get("science_time_bounds", {}).get("outer_track")
            if outer:
                # Include all nominal path samples and both physically allowed science endpoints.
                exposure_xy = np.vstack((projected(outer), xy, time_xy))
                areas.append(
                    (
                        historical_area(exposure_xy, agreement["radius_m"]),
                        "#7f9bd1",
                        0.36,
                        "Historical TLE P95 · full exposure",
                    )
                )
            areas.append(
                (
                    historical_area(time_xy, agreement["radius_m"]),
                    "#5364a7",
                    0.26,
                    "Historical TLE P95 · midpoint",
                )
            )
            areas = [area for area in areas if area[0] is not None]
            for vertices, color, alpha, _ in areas:
                ax.fill(*vertices.T, color=color, alpha=alpha, zorder=1, linewidth=0.7)
        # Width is graphical; only the endpoints of the pale line represent bounds.
        ax.plot(*time_xy.T, color=TIMING, lw=6, alpha=0.45, solid_capstyle="butt", zorder=2)
    ax.plot(*xy.T, color=TLE, lw=3.0, zorder=4)
    near = np.flatnonzero([inside(p) for p in xy])
    if len(near) > 1:
        i0 = near[len(near) // 3]
        i1 = near[min(len(near) - 1, len(near) * 2 // 3)]
        direction(ax, xy[i0], xy[i1], TLE)
    for point, marker in ((xy[0], "o"), (xy[-1], "s")):
        if inside(point):
            ax.scatter(
                *point, marker=marker, s=42, facecolor=TLE, edgecolor="white", lw=0.9, zorder=7
            )
    ax.scatter(0, 0, s=45, marker="+", color=INK, lw=1.4, zorder=7)
    notes = []
    kind = "unavailable"
    if rf.get("status") == "conditional_xy":
        rtrack = rf["science"]
        ax.plot(*rxy.T, color=RF, lw=2.1, linestyle="--", zorder=5)
        for point, marker in ((rxy[0], "o"), (rxy[-1], "s")):
            if inside(point):
                ax.scatter(
                    *point, marker=marker, s=43, facecolor="white", edgecolor=RF, lw=1.3, zorder=7
                )
        rmid = local.project(*midpoint(rtrack, row["midpoint_utc_ns"]))
        if inside(rmid):
            ax.scatter(*rmid, marker="x", s=55, color=RF, zorder=8)
        else:
            notes.append("RF midpoint on far side of Earth")
        fold = projected(rf["midpoint_folds"])
        kind, hull, span = fold_envelope(fold)
        if kind == "area":
            ax.fill(*hull.T, facecolor=RF, alpha=0.26, edgecolor=RF, lw=1.25, zorder=3)
        elif kind == "line":
            ax.plot(*hull.T, color=RF, alpha=0.55, lw=2, zorder=3)
        detail_inset(fig, fold, kind, hull, span)
        present = np.array([inside(p) for p in fold])
        ax.scatter(*fold[present].T, s=21, facecolor="none", edgecolor=RF, lw=0.8, zorder=6)
        notes.append(f"Midpoint fits in view  {present.sum()}/{len(fold)}")
        notes.append(span_label(span))
    else:
        notes.append("RF ground track unavailable")
    land = ["Ocean", "Land", "Lake"][int(classify(lon, lat))]
    context = fig.add_axes([0.793, 0.565, 0.161, 0.245])
    reach = max((np.max(np.abs(vertices)) for vertices, *_ in areas), default=0)
    area_clipped = any(not np.all(abs(vertices - center) <= half) for vertices, *_ in areas)
    context_km = max(20.0, 5 * np.ceil(1.25 * reach / 5)) if area_clipped else 125.0
    context.imshow(
        local_background(local, half_width_km=context_km, pixels=132),
        origin="lower",
        extent=(-context_km, context_km, -context_km, context_km),
        cmap=BASE,
        vmin=0,
        vmax=2,
        interpolation="nearest",
    )
    for vertices, color, alpha, _ in areas:
        context.fill(*vertices.T, color=color, alpha=alpha, zorder=1, linewidth=0.7)
    if areas:
        context.plot(*xy.T, color=TLE, lw=1.0)
    context.plot(0, 0, "+", color=TLE, ms=9, mew=1.8)
    context.set_title(
        f"{2 * context_km:g} km geographic context", fontsize=10, weight="bold", loc="left"
    )
    context.set(
        xlim=(-context_km, context_km),
        ylim=(-context_km, context_km),
        xlabel="East (km)",
        ylabel="North (km)",
    )
    same_scale(context)
    side.text(0, 1, "Catalog midpoint", va="top", fontsize=12, color=INK, fontweight="bold")
    side.text(
        0,
        0.932,
        f"{abs(lat):.5f}° {'N' if lat >= 0 else 'S'}   {abs(lon):.5f}° {'E' if lon >= 0 else 'W'}\n"
        f"{land} on the Natural Earth basemap",
        va="top",
        fontsize=10,
        linespacing=1.5,
        color=INK,
    )
    names = [
        Line2D([], [], color=TLE, lw=2.5, label="Catalog science interval"),
        Line2D([], [], color=TLE, marker="o", ls="", label="Start"),
        Line2D([], [], color=TLE, marker="s", ls="", label="Exclusive end"),
    ]
    if row.get("time_bounds"):
        names.append(Line2D([], [], color=TIMING, alpha=0.55, lw=5, label="UTC midpoint bounds"))
        names.extend(
            Patch(facecolor=color, alpha=alpha, label=label) for _, color, alpha, label in areas
        )
    if rf.get("status") == "conditional_xy":
        names.extend(
            [
                Line2D([], [], color=RF, ls="--", label=CONDITIONAL_RF),
                Line2D(
                    [], [], marker="o", mec=RF, mfc="none", ls="", label="Random-fold midpoint fit"
                ),
            ]
        )
        if kind == "area":
            names.append(
                Patch(facecolor=RF, alpha=0.26, edgecolor=RF, label="Observed midpoint-fit area")
            )
    side.legend(
        handles=names,
        loc="upper left",
        bbox_to_anchor=(-0.03, 0.81),
        borderaxespad=0,
        frameon=False,
        fontsize=9,
        labelspacing=0.42,
    )
    duration = (int(science["utc_ns"][-1]) - int(science["utc_ns"][0])) / 1e9
    endpoints = ", ".join(
        x for x, p in zip(("start", "end"), xy[[0, -1]], strict=True) if not inside(p)
    )
    bound = row.get("midpoint_bounds_utc_ns")
    lower = [f"Science duration {duration:g} s"]
    if endpoints:
        lower.append(f"Catalog {endpoints} outside window")
    if bound:
        lower.append(f"Midpoint UTC bracket {(bound[1] - bound[0]) / 1e9:.3f} s wide")
    if empirical:
        crop_note = " · area clipped" if area_clipped else ""
        lower.append(f"Historical TLE P95  {agreement['radius_m'] / 1000:.2f} km{crop_note}")
    lower.extend(notes)
    side.text(0, 0.40, "\n".join(lower), va="top", fontsize=9.2, linespacing=1.34, color=INK)
    detail = "The timing bracket measures clock alignment."
    if empirical:
        detail += (
            "\nPale area covers earliest start to latest end.\nP95 is historical TLE disagreement."
        )
    else:
        detail += "\nThe TLE has no stated position-error radius."
    if rf.get("status") == "conditional_xy":
        detail += (
            "\n\nRF uses fitted X/Y with catalog altitude and\nhemisphere. "
            "The fold envelope is uncalibrated."
        )
    side.text(0, 0.13, detail, va="top", fontsize=8.5, linespacing=1.32, color="#485767")
    elevation_panel(fig, row.get("elevation", {}))
    footer(fig, row)
    return fig


def render(output, recording, clock):
    """Write the two clock-specific artifacts only when a causal object is available."""
    if clock["status"] not in ("id_confirmed", "position_candidate"):
        return {}
    artifacts = {}
    for kind, draw in (("global", global_map), ("local", local_map)):
        filename = f"clock-{clock['clock']:02d}-ground-track-{kind}.png"
        fig = draw(clock, recording)
        fig.savefig(
            output / filename,
            dpi=140,
            facecolor="white",
            metadata={
                "Title": f"{recording} | clock {clock['clock']} | {kind} ground track",
                "Description": (
                    "Causal catalog ground track on WGS84. Basemap from public-domain "
                    "Natural Earth land and lakes, vector release v5.1.2."
                ),
            },
        )
        fig.clear()
        artifacts[kind] = filename
    return artifacts
