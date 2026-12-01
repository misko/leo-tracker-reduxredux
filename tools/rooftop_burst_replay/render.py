"""Render a burst replay using only its measured synchronization and payload results."""

import csv
from pathlib import Path

import numpy as np
from matplotlib.colors import ListedColormap
from matplotlib.figure import Figure
from matplotlib.patches import Patch

from leo.contracts.starlink_frequency import channel_from_id_if

BLUE = "#315b85"
TEAL = "#007d73"
ORANGE = "#bf581a"
GREY = "#86909b"
FOLD_COLORS = ("#08605f", "#c04e21", "#3a60a7", "#935182")
AXES = "XYZ"
GROUPS = {
    "seeds": "Original starts",
    "recovered": "All recovered",
    "new": "Newly recovered",
    "overlap": "Recovered originals",
}
BASE_COLUMNS = (
    "track",
    "slot",
    "time_ms",
    "predicted_sample",
    "seed_sample",
    "seed_cfo_hz",
    "seed_pss",
    "seed_sss",
    "target_sample",
    "target_cfo_hz",
    "correction_hz",
    "target_pss",
    "target_sss",
    "accepted",
    "new",
    "timing_adjustment_ns",
    "controls_tested",
    "controls_passed",
    "max_control_sum",
)


def slot_rows(source, tracks):
    rate = source["sample_rate_hz"]
    for track_number, track in enumerate(tracks, start=1):
        for slot in track["slots"]:
            seed, target = slot["seed"], slot["target"]
            predicted = slot["predicted_sample"]
            start = next(
                (
                    s
                    for s in (
                        predicted,
                        (target or {}).get("sample_index"),
                        (seed or {}).get("sample_index"),
                    )
                    if s is not None
                ),
                None,
            )
            controls = {k: v for k, v in slot["controls"].items() if v is not None}
            row = dict.fromkeys(BASE_COLUMNS)
            row.update(
                track=track_number,
                slot=slot["slot"],
                predicted_sample=predicted,
                time_ms=start * 1000 / rate if start is not None else None,
                controls_tested=len(controls),
                controls_passed=sum(bool(v["accepted"]) for v in controls.values()),
                max_control_sum=max((sum(v["sync"]) for v in controls.values()), default=None),
            )
            if seed is not None:
                row.update(
                    seed_sample=seed["sample_index"],
                    seed_cfo_hz=seed["cfo_hz"],
                    seed_pss=seed["sync"][0],
                    seed_sss=seed["sync"][1],
                )
            if target is not None:
                row.update(
                    target_sample=target["sample_index"],
                    target_cfo_hz=target["cfo_hz"],
                    correction_hz=-target["cfo_hz"],
                    target_pss=target["sync"][0],
                    target_sss=target["sync"][1],
                    accepted=bool(target["accepted"]),
                    new=bool(target["accepted"] and seed is None),
                )
                if predicted is not None:
                    row["timing_adjustment_ns"] = (target["sample_index"] - predicted) * 1e9 / rate
            for name, control in controls.items():
                for field in ("sample_index", "cfo_hz", "accepted"):
                    row[f"{name}_{field}"] = control[field]
                row[f"{name}_pss"], row[f"{name}_sss"] = control["sync"]
            yield row


def _stack(group):
    return group.get("id_linked_stack", group.get("unattributed_stack", {}))


def _empty(title, message):
    fig = Figure(figsize=(9, 2.5), layout="constrained")
    ax = fig.subplots()
    ax.set_axis_off()
    ax.text(0.02, 0.68, title, fontsize=16, weight="bold", transform=ax.transAxes)
    ax.text(0.02, 0.38, message, fontsize=11, transform=ax.transAxes)
    return fig


def _recording_label(source):
    name = Path(source["path"]).name
    center = source.get("center_hz")
    if center is None:
        return name
    try:
        channel = channel_from_id_if(center)
    except ValueError:
        return name
    return f"{name}   ·   Ch {channel} ({center / 1e6:.3f} MHz IF)"


def _xy_motion_figure(source, number, result):
    title = "X and Y predictions on randomly held-out frames"
    recording = _recording_label(source)
    if result is None:
        return _empty(title, f"{recording}\nNo periodic frame clock passed acquisition.")
    caption = f"{recording}   ·   Clock {number}   ·   {result['eligible_frames']} eligible frames"
    if result["status"] != "analyzed":
        return _empty(title, f"{caption}\n{result['reason']}")

    bits = result["bit_indices_lsb0"]
    fig = Figure(figsize=(10, 6.5), facecolor="white")
    fig.subplots_adjust(left=0.092, right=0.965, top=0.74, bottom=0.145, hspace=0.42)
    fig.suptitle(title, x=0.092, y=0.97, ha="left", fontsize=17, weight="bold")
    fig.text(0.092, 0.9, caption, fontsize=11)
    panels = fig.subplots(2, sharex=True, sharey=True)
    for axis, panel in zip(("X", "Y"), panels, strict=True):
        values = result["axes"][axis]
        panel.axvspan(28.5, 36.5, color="#e6edf2", zorder=0)
        panel.axhline(0, color=GREY, lw=0.8)
        for model, label, color, style in (
            ("moving", "Constant velocity", TEAL, "-"),
            ("static", "Fixed coordinate", ORANGE, "--"),
            ("free_bit", "Independent fixed bit", BLUE, ":"),
        ):
            panel.plot(
                bits, values["per_bit"][model]["score"], style, color=color, lw=1.9, label=label
            )
        panel.set_title(f"{axis}63 (MSB)", loc="left", fontsize=10)
        panel.set_title(f"{axis}0 (LSB) outside view →", loc="right", fontsize=10)
        panel.set_ylabel(f"{axis} agreement")
        panel.grid(axis="y", color="#dee4e8", lw=0.6)
        panel.spines[["right", "top"]].set_visible(False)
    handles, labels = panels[0].get_legend_handles_labels()
    fig.legend(
        handles, labels, ncols=3, loc="upper left", bbox_to_anchor=(0.083, 0.87), frameon=False
    )
    panels[-1].set(
        xlim=(63.5, 28.5),
        ylim=(-1.04, 1.04),
        xticks=[63, 59, 55, 51, 47, 43, 39, 37, 35, 32, 29],
        xlabel="Position bit index",
    )
    fig.text(
        0.092,
        0.035,
        "Higher signed agreement indicates stronger measured phase support. "
        "Shading marks bits 36–29 excluded from fitting.",
        fontsize=9.7,
    )
    return fig


def render_xy_motion(path, source, number, result):
    _xy_motion_figure(source, number, result).savefig(path, dpi=145)


def _frequency_figure(source, sync):
    title = f"{_recording_label(source)}   ·   Linear frequency correction"
    tracks = sync["tracks"]
    if not tracks:
        return _empty(title, "No periodic frame clock passed acquisition in this recording.")
    rate = source["sample_rate_hz"]
    duration = (source["end_sample_sequence"] - source["first_sample_sequence"]) / rate
    fig = Figure(figsize=(10.2, 0.65 + 4.15 * len(tracks)), layout="constrained")
    fig.suptitle(title, fontsize=15, weight="bold", ha="left", x=0.07)
    panels = fig.subplots(2 * len(tracks), 1, squeeze=False, height_ratios=[2.8, 1] * len(tracks))[
        :, 0
    ]
    for i, track in enumerate(tracks):
        curve, strip = panels[2 * i : 2 * i + 2]
        tested = [s for s in track["slots"] if s["target"] is not None]
        for fold, color in enumerate(FOLD_COLORS):
            group = [s for s in tested if s["fold"] == fold]
            times = [1000 * s["predicted_sample"] / rate for s in group]
            correction = [-s["target"]["cfo_hz"] / 1000 for s in group]
            curve.plot(times, correction, "o-", markersize=3, lw=1.0, color=color)
            strip.plot(times, [fold + 1] * len(times), "|", ms=8, mew=1.6, color=color)
        full = track["full_window_fit"]
        if full["status"] == "fitted":
            seconds = np.array([0, duration])
            received_hz = full["cfo_hz"] + full["slope_hz_s"] * (seconds - full["reference_time_s"])
            curve.plot(
                1000 * seconds,
                -received_hz / 1000,
                "--",
                lw=1.7,
                color="#172438",
                label="Full-window fit",
            )
            curve.legend(loc="best", fontsize=9)
        else:
            curve.text(
                0.02,
                0.04,
                f"Full-window fit unavailable ({full['status']})",
                transform=curve.transAxes,
                fontsize=9,
            )
        accepted = sum(s["target"]["accepted"] for s in tested)
        curve.set_title(
            f"Clock {i + 1}   ·   {accepted} accepted / {len(tested)} tested frame starts",
            loc="left",
            fontsize=11,
            weight="bold",
        )
        curve.set_ylabel("Digital correction (kHz)")
        curve.tick_params(labelbottom=False)
        strip.set_ylabel("Held-out fold")
        strip.set_yticks(range(1, 5))
        strip.set_ylim(4.6, 0.4)
        strip.set_xlabel("Time in recording (ms)")
        for ax in (curve, strip):
            ax.set_xlim(0, duration * 1000)
            ax.grid(True, alpha=0.18)
            ax.set_axisbelow(True)
            ax.spines[["top", "right"]].set_visible(False)
    return fig


def render_frequency_fits(path, source, sync):
    """Show each held frame's applied digital correction and the descriptive all-frame line."""
    _frequency_figure(source, sync).savefig(path, dpi=145)


def _sync_figure(name, tracks, rows, duration, *, random_holdout=False):
    title = f"{name}   ·   Frame synchronization"
    if not tracks:
        return _empty(title, "No frame clock qualified for fractional timing analysis.")
    fig = Figure(figsize=(10.2, 0.65 + 5.25 * len(tracks)), layout="constrained")
    fig.suptitle(title, fontsize=16, weight="bold", ha="left", x=0.075)
    panels = fig.subplots(3 * len(tracks), 1, squeeze=False)[:, 0]
    for i in range(len(tracks)):
        scores, carrier, timing = panels[3 * i : 3 * i + 3]
        track_rows = [r for r in rows if r["track"] == i + 1]
        for label, predicate, y, color, marker in (
            (
                "Strongest control",
                lambda r: r["max_control_sum"] is not None,
                lambda r: r["max_control_sum"],
                GREY,
                "_",
            ),
            (
                "Original start",
                lambda r: r["seed_sample"] is not None,
                lambda r: r["seed_pss"] + r["seed_sss"],
                BLUE,
                ".",
            ),
            (
                "Recovered original",
                lambda r: r["accepted"] and not r["new"],
                lambda r: r["target_pss"] + r["target_sss"],
                TEAL,
                "o",
            ),
            (
                "New start",
                lambda r: r["new"],
                lambda r: r["target_pss"] + r["target_sss"],
                ORANGE,
                "D",
            ),
            (
                "Below criteria",
                lambda r: r["accepted"] is False,
                lambda r: r["target_pss"] + r["target_sss"],
                "#7b4868",
                "x",
            ),
        ):
            group = [r for r in track_rows if predicate(r)]
            if group:
                scores.scatter(
                    [r["time_ms"] for r in group],
                    [y(r) for r in group],
                    label=label,
                    marker=marker,
                    color=color,
                    s=15,
                )
        scores.axhline(0.70, color="#454545", lw=0.9, ls="--", label="Sum threshold")
        scores.set_title(
            f"Clock {i + 1}   ·   {sum(r['accepted'] is True for r in track_rows)}"
            f" accepted / {sum(r['accepted'] is not None for r in track_rows)} tested",
            loc="left",
            fontsize=11,
            weight="bold",
        )
        scores.set_ylabel("PSS + SSS")
        scores.tick_params(labelbottom=False)
        scores.legend(loc="upper left", bbox_to_anchor=(0, 0), ncol=6, fontsize=8, frameon=False)
        tested = [r for r in track_rows if r["accepted"] is not None]
        seeds = [r for r in track_rows if r["seed_sample"] is not None]
        carrier.scatter(
            [r["time_ms"] for r in seeds],
            [-r["seed_cfo_hz"] / 1000 for r in seeds],
            s=10,
            color=BLUE,
            label="Original per-frame correction",
        )
        carrier.scatter(
            [r["time_ms"] for r in tested],
            [r["correction_hz"] / 1000 for r in tested],
            s=11,
            color=TEAL,
            label="Random-frame frequency correction"
            if random_holdout
            else "Correction fitted on other quarters",
        )
        carrier.set_ylabel("Correction (kHz)")
        carrier.tick_params(labelbottom=False)
        carrier.legend(loc="upper left", bbox_to_anchor=(0, 0), fontsize=8, ncol=2, frameon=False)
        timing.axhline(0, color=GREY, lw=0.7)
        for new, color, label in (
            (False, TEAL, "Other tested starts"),
            (True, ORANGE, "New starts"),
        ):
            group = [r for r in tested if r["new"] is new and r["timing_adjustment_ns"] is not None]
            if group:
                timing.scatter(
                    [r["time_ms"] for r in group],
                    [r["timing_adjustment_ns"] for r in group],
                    s=13,
                    color=color,
                    label=label,
                )
        timing.set_ylabel("Shift from predicted\nstart (ns)")
        timing.set_xlabel("Time in recording (ms)")
        for ax in (scores, carrier, timing):
            ax.set_xlim(0, duration)
            ax.grid(axis="y", alpha=0.17)
            ax.spines[["right", "top"]].set_visible(False)
    return fig


def _payload_figure(name, payload):
    title = f"{name}   ·   Payload evidence"
    if not payload:
        return _empty(title, "No frame clock was available for ID or coordinate analysis.")
    fig = Figure(figsize=(10.8, 0.9 + 2.95 * len(payload)), layout="constrained")
    fig.suptitle(title, fontsize=16, weight="bold", ha="left", x=0.06)
    panels = fig.subplots(len(payload), 2, squeeze=False, width_ratios=[1, 1.22])
    colors = ["#eceef0", "#8da9bf", "#007d73", "#b95519"]
    for i, groups in enumerate(payload):
        counts, bits = panels[i]
        labels = [label for label in GROUPS if label in groups]
        y = np.arange(len(labels))
        total = [groups[label]["detections"] for label in labels]
        counts.barh(y, total, color="#b3c4d1", label="Detected starts", height=0.72)
        for j, label in enumerate(labels):
            usable = _stack(groups[label]).get("used_epochs")
            if usable is not None:
                counts.barh(j, usable, color=TEAL, height=0.38)
            counts.annotate(
                f"{usable if usable is not None else '—'} / {total[j]}",
                (total[j], j),
                xytext=(3, 0),
                textcoords="offset points",
                va="center",
                fontsize=8,
            )
        group_labels = []
        for label in labels:
            identity = groups[label]["full_id"].get("low16")
            id_label = f"ID {identity}" if identity is not None else "16-bit ID unresolved"
            group_labels.append(f"{GROUPS[label]}\n{id_label}")
        counts.set_yticks(y, group_labels, fontsize=8)
        counts.invert_yaxis()
        counts.set_xlim(0, max(max(total, default=0), 4) * 1.45)
        counts.set_title(
            f"Clock {i + 1}   ·   Usable XYZ epochs / starts", loc="left", fontsize=10.5
        )
        counts.set_xlabel("Frame count")
        counts.spines[["top", "right"]].set_visible(False)
        image = np.zeros((3, 64), dtype=int)
        recovered = groups.get("recovered", {})
        stack = _stack(recovered)
        for decision in stack.get("decisions", []):
            axis, bit = AXES.index(decision["axis"]), decision["bit_lsb0"]
            image[axis, bit] = 2 + decision["hypothesis"] if decision["passes"] else 1
        bits.imshow(
            image,
            aspect="auto",
            interpolation="nearest",
            cmap=ListedColormap(colors),
            vmin=0,
            vmax=3,
        )
        bits.set_yticks(range(3), list(AXES))
        bits.hlines([0.5, 1.5], -0.5, 63.5, colors="white", lw=1)
        bits.set_xticks([0, 8, 16, 24, 32, 40, 48, 56, 63])
        bits.set_xlabel("X/Y/Z bit index   ·   0 (LSB) to 63 (MSB) for each axis")
        bits.set_title(
            "All recovered starts   ·   Coordinate bit decisions", loc="left", fontsize=10.5
        )
        bits.legend(
            handles=[
                Patch(color=color, label=label)
                for color, label in zip(
                    colors, ("Untested", "Tested", "Passed, bit 0", "Passed, bit 1"), strict=True
                )
            ],
            loc="upper center",
            bbox_to_anchor=(0.5, -0.30),
            ncol=4,
            fontsize=8,
            frameon=False,
        )
    return fig


def _summary(source, sync, payload, rows):
    tracks = sync["tracks"]
    lines = [
        f"# Rooftop replay of {Path(source['path']).name}",
        "",
        f"Recorded at {source['sample_rate_hz'] / 1e6:g} MS/s complex with receiver IF "
        f"{source['center_hz'] / 1e6:.6f} MHz. "
        f"Native acquisition found {sync['seed_count']} seed starts. "
        f"The clock fit yielded {len(tracks)} track{'s' if len(tracks) != 1 else ''}.",
        "",
        "![Frame synchronization](synchronization.png)",
        "",
        "![ID and coordinate analysis](payload.png)",
        "",
    ]
    if not tracks:
        lines.append("No frame clock qualified for the fractional timing or payload tests.")
    if sync.get("holdout", {}).get("method") == "random-frame-linear-v1":
        lines.extend(
            ["", "![Random-frame and full-window frequency fits](random-linear-fits.png)", ""]
        )
    for i, groups in enumerate(payload, start=1):
        selected = [r for r in rows if r["track"] == i]
        n = sum(r["accepted"] is True for r in selected)
        tested = sum(r["accepted"] is not None for r in selected)
        controls = sum(r["controls_tested"] for r in selected)
        passed = sum(r["controls_passed"] for r in selected)
        added = sum(r["new"] is True for r in selected)
        lines.extend(
            [
                f"## Frame clock {i}",
                "",
                f"**{n}/{tested} tested slots passed**, including {added} newly recovered "
                f"starts. The fitted clock has {len(selected)} opportunities. "
                f"{passed}/{controls} tested controls passed.",
                "",
                "| Group | Starts | Accepted ID (16-bit) | Usable XYZ epochs | "
                "Reliable X / Y / Z bits | Tested X / Y / Z bits |",
                "|---|---:|---:|---:|---|---|",
            ]
        )
        for key, label in GROUPS.items():
            if key not in groups:
                continue
            group = groups[key]
            stack = _stack(group)
            data = group["full_id"]
            number = data.get("low16")
            identity = str(number) if number is not None else "—"
            if number is None and data.get("low15") is not None:
                identity = f"{data['low15']} (15-bit only)"
            hits = (
                " / ".join(str(sum(d["axis"] == a for d in stack["passed"])) for a in AXES)
                if stack
                else "—"
            )
            bits = " / ".join(str(stack["tested_by_axis"][a]) for a in AXES) if stack else "—"
            lines.append(
                f"| {label} | {group['detections']} | {identity} | "
                f"{stack.get('used_epochs', '—')} | {hits} | {bits} |"
            )
        recovered = groups.get("recovered", {})
        fits = recovered.get("full_id", {}).get("decision", {}).get("primary_fits", {})
        for method, label in (
            ("all_words_equal_weight", "Equal weighting"),
            ("all_words_sync_weight", "Sync weighting"),
        ):
            if method in fits:
                half = fits[method]
                groups_label = (
                    ("in random group A", "in random group B")
                    if recovered["full_id"].get("split")
                    else ("early", "late")
                )
                lines.extend(
                    [
                        "",
                        f"{label} on all recovered starts yielded "
                        f"{half['early_number']} {groups_label[0]} and "
                        f"{half['late_number']} {groups_label[1]} "
                        "for the low 15 ID bits.",
                    ]
                )
        if "unattributed_stack" in recovered:
            lines.extend(["", "The all-recovered coordinate stack has no accepted spacecraft ID."])
        if "single_frame" in recovered:
            s = recovered["single_frame"]
            lines.extend(
                [
                    "",
                    f"Single-frame checks yielded {s['marker_passes']} passing marker layouts. "
                    "The separate axis phase-quality checks passed on "
                    + ", ".join(f"{s['axis_passes'][a]} for {a}" for a in AXES)
                    + " layouts. A single-frame coordinate requires both checks.",
                ]
            )
        lines.append("")
    lines += [
        "",
        "Both preambles must score at least 0.25 and sum to at least 0.70. "
        "Each tested slot uses three fractional arrival times and a frequency correction "
        + (
            "estimated on randomly interleaved training frames."
            if sync.get("holdout", {}).get("method") == "random-frame-linear-v1"
            else "estimated from other quarters of the recording."
        ),
        "",
        "[Per-frame measurements and controls](frames.csv)",
        "",
    ]
    return "\n".join(lines)


def render_sync(path, source, sync):
    """Render the native synchronization and displaced controls, including quiet captures."""
    tracks = sync["tracks"]
    rows = list(slot_rows(source, tracks))
    duration = (source["end_sample_sequence"] - source["first_sample_sequence"]) * (
        1000 / source["sample_rate_hz"]
    )
    random_holdout = sync.get("holdout", {}).get("method") == "random-frame-linear-v1"
    _sync_figure(
        _recording_label(source), tracks, rows, duration, random_holdout=random_holdout
    ).savefig(path, dpi=145)


def render(output: Path, source: dict, sync: dict, payload: list) -> None:
    """Write deterministic PNGs, CSV, and Markdown for one verified recording."""
    tracks = sync["tracks"]
    if len(tracks) != len(payload):
        raise ValueError("each synchronization track needs a corresponding payload result")
    rows = list(slot_rows(source, tracks))
    control_fields = sorted({key for row in rows for key in row} - set(BASE_COLUMNS))
    with (output / "frames.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=[*BASE_COLUMNS, *control_fields], lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(rows)
    name = _recording_label(source)
    render_sync(output / "synchronization.png", source, sync)
    if sync.get("holdout", {}).get("method") == "random-frame-linear-v1":
        render_frequency_fits(output / "random-linear-fits.png", source, sync)
    payload_figure = _payload_figure(name, payload)
    payload_figure.savefig(output / "payload.png", dpi=145)
    (output / "summary.md").write_text(_summary(source, sync, payload, rows), encoding="utf-8")
