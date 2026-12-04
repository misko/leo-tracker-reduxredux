"""Render the promoted FULLSAMP05 readout and separate per-recording experiments."""

import numpy as np
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator

from . import fs05_diagnostics_motion as motion
from . import fs05_diagnostics_sources as sources
from . import fullsamp05_windows, recovery_report

DIAGNOSTICS = "fullsamp05-diagnostics.json"
NAMES = ("fusion", "motion", "windows", "peers", "layout", "assignment")
ARMS = ("Target", "Following symbol", "342 µs control", "620 µs control")
COLORS = ("#116f68", "#a6532c", "#795c87", "#78899a")


def broad_windows(soft, time, fold, masks, ones):
    """FS04's all-bit 75%-overlap arms. Each proposal fills blanks independently of production."""
    full = fullsamp05_windows.fit_scope(soft, fold)
    bits = np.arange(64, dtype=np.uint64)
    occupied = ((masks[..., None] >> bits) & 1).astype(bool)
    negative = ((ones[..., None] >> bits) & 1).astype(bool)
    results = {}
    for width in (300, 400):
        positive, minus = full > 0, full < 0
        for lo, hi in fullsamp05_windows.edges(width, overlap=75):
            rows = np.flatnonzero((lo <= time) & (time < hi))
            if len(rows) < 19:
                continue
            local = fullsamp05_windows.fit_scope(soft[rows], fold[rows])
            positive[rows] |= local > 0
            minus[rows] |= local < 0
        votes = (positive.astype("i1") - minus).reshape(len(time), 4, 3, 64)
        observed = votes != 0
        results[str(width)] = dict(
            hop_ms=width // 4,
            axes={
                axis: dict(
                    raw_by_bit=observed[:, :, a].sum(0).tolist(),
                    added_by_bit=(observed[:, 0, a] & ~occupied[:, a]).sum(0).tolist(),
                    opposite_by_bit=(
                        observed[:, 0, a]
                        & occupied[:, a]
                        & ((votes[:, 0, a] < 0) != negative[:, a])
                    )
                    .sum(0)
                    .tolist(),
                )
                for a, axis in enumerate("XYZ")
            },
        )
    return results


def experimental(soft, time, fold, slot, base_mask, base_ones, *, ledger04=None, prediction=None):
    """Score broad windows and the FS04 motion diagnostic on aligned, native dual-readout IQ."""
    return dict(
        broad_windows=broad_windows(soft, time, fold, base_mask, base_ones),
        moving_pairs=motion.evaluate(
            soft, time, fold, slot, base_mask, base_ones, prediction=prediction
        ),
    )


def _empty(ax, message):
    ax.set_axis_off()
    ax.text(0.5, 0.5, message, ha="center", va="center", transform=ax.transAxes, wrap=True)


def _bit_image(fig, ax, rows, names, *, label, upper=False, field_width=64):
    if upper:
        low = 48
        ticks = [63, 60, 56, 52, 48]
    else:
        low = 0
        ticks = [63, 48, 32, 16, 0] if field_width == 64 else [15, 12, 8, 4, 0]
    matrix = np.asarray(rows)[:, low:]
    im = ax.imshow(
        matrix,
        interpolation="nearest",
        aspect="auto",
        cmap="GnBu",
        vmin=0,
        vmax=max(1, float(matrix.max(initial=0))),
        extent=(low - 0.5, field_width - 0.5, len(names) - 0.5, -0.5),
    )
    ax.set_xlim(field_width - 0.5, low - 0.5)
    ax.set_xticks(
        ticks,
        [f"MSB {i}" if i == field_width - 1 else "LSB 0" if i == 0 else str(i) for i in ticks],
    )
    ax.set_yticks(range(len(names)), names)
    if upper:
        ax.set_xlabel("Upper position bits   ·   LSB 0 lies outside this view")
    fig.colorbar(im, ax=ax, pad=0.02, shrink=0.85, label=label)


def _head(recording, title):
    fig = Figure(figsize=(11, 5.3), layout="constrained")
    fig.suptitle(f"{title}\n{recording}   ·   FULLSAMP05", fontsize=15, fontweight="semibold")
    return fig


def _fusion(recording, clocks):
    fig = _head(recording, "Upper coordinate signs supported by random held frames")
    if not clocks:
        _empty(fig.subplots(), "No acquired frame clock. There are no held coordinate readings.")
        return fig
    a, b = fig.subplots(1, 2, width_ratios=(1.35, 1))
    rows, labels = [], []
    for axis in "XYZ":
        for key, name in (
            ("baseline", "FULLSAMP04"),
            ("added", "Added by fusion"),
            ("strict_added", "Two families¹"),
        ):
            rows.append(sum(np.array(c["axes"][axis]["counts_by_bit"][key]) for c in clocks))
            labels.append(f"{axis}   {name}")
    _bit_image(fig, a, rows, labels, label="Frame readings", upper=True)
    counts = np.sum(
        [
            c["axes"][axis]["placement_blank_counts_by_bit"]["core_upper"]
            for c in clocks
            for axis in "XYZ"
        ],
        axis=(0, 2),
    )
    _bars(b, counts, ARMS, "Upper signs supported on the same FULLSAMP04 blanks")
    fig.supxlabel(
        "¹ Additions also supported by short and long windows. Each clock is fit separately.",
        fontsize=9,
    )
    return fig


def _bars(ax, counts, labels, xlabel):
    bars = ax.barh(labels, counts, color=list(COLORS[: len(labels)]))
    ax.invert_yaxis()
    ax.bar_label(bars, padding=3, fmt="%.0f")
    ax.set_xlim(0, max(1, max(counts, default=0)) * 1.22)
    ax.set_xlabel(xlabel, wrap=True, fontsize=9)
    ax.xaxis.set_major_locator(MaxNLocator(nbins=4, integer=True))
    ax.spines[["top", "right"]].set_visible(False)


def _windows(recording, clocks):
    fig = _head(recording, "Experimental all-bit window fits")
    if not clocks:
        _empty(fig.subplots(), "No acquired clock for the 300 ms and 400 ms window fits.")
        return fig
    left, right = fig.subplots(1, 2, width_ratios=(1.5, 1))
    data = [c["experimental"]["broad_windows"] for c in clocks]
    rows, labels = [], []
    for width in ("300", "400"):
        for axis in "XYZ":
            rows.append(sum(np.asarray(d[width]["axes"][axis]["added_by_bit"]) for d in data))
            labels.append(f"{width} ms   {axis}")
    _bit_image(fig, left, rows, labels, label="FULLSAMP04 blanks filled")
    left.set_title("Held target readings by binary64 bit", fontsize=11)
    ix = np.arange(4)
    for i, width in enumerate(("300", "400")):
        counts = np.sum(
            [d[width]["axes"][a]["raw_by_bit"] for d in data for a in "XYZ"], axis=(0, 2)
        )
        right.barh(ix + (i - 0.5) * 0.33, counts, height=0.33, color=COLORS[i], label=f"{width} ms")
    right.set_yticks(ix, ARMS)
    right.invert_yaxis()
    right.set_xlabel("All supported readings before overlay")
    right.legend(frameon=False)
    fig.supxlabel(
        "Each width includes the full-second fit and runs at 75% overlap. "
        "Experimental signs stay separate from the primary readout.",
        fontsize=9,
    )
    return fig


def _motion(recording, clocks):
    fig = _head(recording, "Experimental motion fits on changing sign pairs")
    scored = [
        c["experimental"]["moving_pairs"]
        for c in clocks
        if c["experimental"]["moving_pairs"]["status"] == "scored"
    ]
    if not scored:
        frames = sum(c["experimental"]["moving_pairs"]["clean_frames"] for c in clocks)
        _empty(
            fig.subplots(),
            f"{len(clocks)} acquired clocks · {frames} clean frame readings.\n"
            "Each fit requires 24 clean frames with at least two in every random fold.",
        )
        return fig
    left, right = fig.subplots(1, 2, width_ratios=(1.5, 1))
    rows = [sum(np.asarray(c["axes"][a]["new_readings"])[0] for c in scored) for a in "XYZ"]
    _bit_image(fig, left, rows, list("XYZ"), label="Experimental target additions")
    left.set_title("Only the 47 preselected indices are tested", fontsize=11)
    counts = np.sum([c["axes"][a]["both_agree"] for c in scored for a in "XYZ"], axis=(0, 2))
    _bars(right, counts, ARMS, "Opposite-sign pairs corroborated by both phase readers")
    fig.supxlabel(
        "Each pair shares a random fold and a 25-slot phase. "
        "Reference disagreements veto target additions. "
        f"{len(scored)}/{len(clocks)} clocks qualified.",
        fontsize=9,
    )
    return fig


def _peers(recording, data):
    fig = _head(recording, "Measured clock activity and peer-preamble overlap")
    occupancy = data["occupancy_by_clock"]
    if not occupancy:
        _empty(fig.subplots(), "No accepted starts from which to measure clock overlap.")
        return fig
    top, bottom = fig.subplots(2, 1)
    im = top.imshow(
        occupancy,
        aspect="auto",
        interpolation="nearest",
        cmap="GnBu",
        extent=(0, 1, len(occupancy) + 0.5, 0.5),
        vmin=0,
    )
    top.set(
        yticks=range(1, len(occupancy) + 1), ylabel="Clock", xlabel="Time in science window (s)"
    )
    fig.colorbar(im, ax=top, label="Starts per 20 ms")
    target = [r for r in data["intersections"] if r["field"] == "target"]
    if target:
        bottom.scatter(
            [r["start_sample"] / data["sample_rate_hz"] for r in target],
            [100 * r["overlap_samples"] / data["fft_samples"] for r in target],
            s=9,
            color=COLORS[0],
        )
        bottom.set(
            xlim=(0, 1),
            ylim=(0, 105),
            xlabel="Time in science window (s)",
            ylabel="XYZ FFT overlap (%)",
        )
    else:
        _empty(bottom, "No measured peer preamble intersects a target XYZ FFT.")
    fig.supxlabel(
        f"{data['shared_bins']}/50 bins contain multiple clocks. "
        f"{data['target_frames_touched']} target frames touched. "
        "Only known peer preambles are tested. No subtraction applied.",
        fontsize=9,
    )
    return fig


def _layout(recording, data):
    fig = _head(recording, "Guarded receiver coverage by candidate record layout")
    axes = fig.subplots(2, 2)
    count = data["frames"]
    for ax, (field, size) in zip(
        axes.flat, (("ID", 16), ("X", 64), ("Y", 64), ("Z", 64)), strict=True
    ):
        rows = []
        for d in ("24", "40"):
            r = data["layouts"][d][field]
            rows.append(
                np.asarray(r["frames_in_band"]) * (100 / count)
                if count
                else np.asarray(r["zero_offset_in_band"], dtype=int) * 100
            )
        _bit_image(
            fig,
            ax,
            rows,
            ["D24", "D40"],
            label="In band (%)" if count else "0 / 100",
            field_width=size,
        )
        ax.set_title("Spacecraft ID" if field == "ID" else field + " position", loc="left")
    lo, hi = np.asarray(data["guarded_if_hz"]) / 1e6
    label = (
        f"Observed CFO on {count} frames" if count else "No acquired clock · zero-CFO geometry only"
    )
    fig.supxlabel(
        f"{label}   ·   Guarded IF {lo:.3f}–{hi:.3f} MHz   ·   {data['passband_model']}\n"
        "Each directory is a hypothesis. Coverage alone cannot establish "
        "a record address or a bit value.",
        fontsize=9,
    )
    return fig


def _assignment(recording, data):
    fig = _head(recording, "Clock assignment of previously unused blind preamble starts")
    stages = (
        "Blind pairs",
        ">12 samples from accepted start",
        "Unique vacant-slot timing + CFO match",
    )
    ax = fig.subplots()
    for i, (arm, label) in enumerate(
        (("target", "Target lag"), ("wrong_lag", "Wrong-lag control"))
    ):
        counts = [data[key][arm] for key in ("blind", "unused", "nominated")]
        bars = ax.barh(
            np.arange(3) + (i - 0.5) * 0.35, counts, height=0.33, color=COLORS[i], label=label
        )
        ax.bar_label(bars, padding=3)
    ax.set_xlim(0, max(1, max(data["blind"].values(), default=0)) * 1.12)
    ax.set_yticks(range(3), stages)
    ax.invert_yaxis()
    ax.set_xlabel("Blind preamble starts")
    ax.legend(frameon=False, loc="lower right")
    note = {
        "scored": "Clock association proposals only",
        "requires_two_measured_clocks": "Requires at least two measured clocks",
        "insufficient_training_seeds": "Insufficient independent training seeds",
    }[data["status"]]
    fig.supxlabel(
        f"{note}   ·   {data['fitted_folds']}/4 folds fit   ·   "
        "No additional frame or spacecraft ID promoted.",
        fontsize=9,
    )
    return fig


def publish(output, source, measured, clocks, ledger05, *, direct):
    tracks = measured["tracks"]
    ledgers = ledger05["clocks"]
    if not len(tracks) == len(ledgers) == len(clocks):
        raise ValueError("FULLSAMP05 and synchronization clock rosters differ")
    if any(
        len(sources.accepted(t)) != c["accepted_frames"]
        or c["accepted_frames"] != ledger["accepted_frames"]
        for t, c, ledger in zip(tracks, clocks, ledgers, strict=True)
    ):
        raise ValueError("FULLSAMP05 diagnostic frames differ from release clocks")
    name = ledger05["recording"]
    report = dict(
        schema="leo.rooftop-fullsamp05-diagnostics/v1",
        recording=name,
        recording_ledger="fullsamp05.json",
        placements=list(ARMS),
        peers=sources.peer_geometry(source, tracks),
        layout=sources.layout(source, tracks),
        assignment=sources.assignment(name, tracks, direct),
    )
    recovery_report.write(output / DIAGNOSTICS, report)
    for key, function, data in (
        ("fusion", _fusion, ledgers),
        ("motion", _motion, ledgers),
        ("windows", _windows, ledgers),
        ("peers", _peers, report["peers"]),
        ("layout", _layout, report["layout"]),
        ("assignment", _assignment, report["assignment"]),
    ):
        fig = function(name, data)
        fig.savefig(
            output / f"fullsamp05-{key}.png",
            dpi=125,
            metadata={"Title": f"FULLSAMP05 · {name} · {key} · 1 s"},
        )
        fig.clear()
