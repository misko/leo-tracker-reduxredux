"""Frame timing and held-out payload evidence for a single one-second capture."""

import json

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D

TIMING = "fullsamp04-timing.png"
CONFIDENCE = "fullsamp04-confidence.png"
DIRECT = "fullsamp04-direct.png"
LEDGER = "fullsamp04.json"
NATIVE, ADDED = "#566980", "#08796d"


def _timing(clocks, duration_s=1.0):
    fig, ax = plt.subplots(figsize=(10, max(2.8, 1.8 + 0.75 * len(clocks))), layout="constrained")
    if not clocks:
        ax.set_axis_off()
        ax.text(
            0.5,
            0.5,
            "No periodic frame clock passed acquisition.",
            ha="center",
            transform=ax.transAxes,
        )
        return fig
    for i, clock in enumerate(clocks):
        for baseline, color in ((True, NATIVE), (False, ADDED)):
            times = [
                s["time_s"]
                for s in clock["slots"]
                if s["accepted"] and bool(s["baseline"]) == baseline
            ]
            y = i + (0 if baseline else 0.32)
            ax.vlines(times, y - 0.12, y + 0.12, color=color, lw=1)
    ax.set(
        xlim=(0, duration_s),
        ylim=(len(clocks) - 0.35, -0.45),
        xlabel="Time into the science recording (s)"
        if duration_s == 1.0
        else "Time into the 200 ms window (s)",
    )
    ax.set_yticks(
        range(len(clocks)),
        [
            f"Clock {c['clock']}\n{c['baseline_starts']:,} original + {c['added_starts']:,} added"
            for c in clocks
        ],
    )
    controls = [
        sum(c["controls"][key] for c in clocks) for key in ("wrong_lag", "time_342us", "time_620us")
    ]
    ax.set_title(
        f"Control detections   Wrong spacing {controls[0]}   ·   342 µs displacement {controls[1]}"
        f"   ·   620 µs displacement {controls[2]}",
        loc="left",
        fontsize=9,
    )
    handles = [
        Line2D([], [], color=c, marker="|", linestyle="none", markersize=10, label=label)
        for c, label in ((NATIVE, "Original frame start"), (ADDED, "Additional quadratic start"))
    ]
    fig.legend(handles=handles, loc="outside lower center", ncols=2, frameon=False)
    ax.spines[["top", "right", "left"]].set_visible(False)
    ax.grid(axis="x", alpha=0.18)
    return fig


def _confidence(clocks):
    fig, (xplot, yplot) = plt.subplots(1, 2, figsize=(11, 3.8), layout="constrained")
    for axis, ax in zip("XY", (xplot, yplot), strict=True):
        rows = [c["axes"][axis] for c in clocks]
        tested, confirmed = (
            np.sum([row[key] for row in rows], axis=0, dtype=int) if rows else np.zeros(64, int)
            for key in ("tested_by_bit", "added_by_bit")
        )
        if tested.shape != (64,) or confirmed.shape != (64,) or np.any(confirmed > tested):
            raise ValueError("Per-bit confirmations exceed the corresponding new-frame forecasts")
        total = int(tested.sum())
        ax.set_title(
            f"{axis} position · {int(confirmed.sum()):,} confirmed / {total:,} tested", fontsize=10
        )
        ax.bar(np.arange(64), tested, width=0.9, color="#c6cfdb", label="Held forecasts tested")
        ax.bar(np.arange(64), confirmed, width=0.9, color=ADDED, label="Both RF readers agree")
        ax.set_xticks([63, 48, 32, 16, 0], ["MSB 63", "48", "32", "16", "LSB 0"], fontsize=9)
        ax.set(
            xlim=(64, -1), ylim=(0, max(1, int(tested.max()) * 1.15)), xlabel="Position bit index"
        )
        if total:
            joint = sum(r["joint_matches"] for r in rows)
            common = sum(r["common_matches"] for r in rows)
            ax.text(
                0.99,
                0.95,
                f"Joint phase {joint / total:.0%}\nSSS-17 {common / total:.0%}",
                transform=ax.transAxes,
                va="top",
                ha="right",
                fontsize=9,
                bbox=dict(facecolor="white", edgecolor="none", alpha=0.84),
            )
        else:
            ax.text(
                0.5,
                0.5,
                "No eligible new-frame forecasts",
                transform=ax.transAxes,
                ha="center",
                color="#495e68",
            )
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(axis="y", alpha=0.15)
    xplot.set_ylabel("Frame-bit decisions on additional starts")
    handles, labels = xplot.get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, loc="outside lower center", ncols=2)
    return fig


def _direct(output, evidence):
    ledgers = []
    for clock in evidence["clocks"]:
        name = f"clock-{clock['clock']:02d}-direct-signs.json"
        if clock["direct_signs_artifact"] != name:
            raise ValueError("Direct sign ledger differs from its frame clock")
        ledgers.append(json.loads((output / name).read_bytes()))
    fig, axes = plt.subplots(3, 1, figsize=(10, 7), sharex=True, sharey=True, layout="constrained")
    for field, ax in zip("XYZ", axes, strict=True):
        counts = np.zeros((4, 64), int)
        coverage = np.zeros(64, int)
        for ledger in ledgers:
            row = ledger["axes"][field]
            counts += np.asarray(row["counts_by_placement_and_bit"], int)
            coverage += np.asarray(row["in_band_and_clean_by_bit"], int)
        with np.errstate(invalid="ignore"):
            shares = 100 * counts / coverage
        for label, rates, color in zip(
            ("Target", "Following symbol", "342 µs control", "620 µs control"),
            shares,
            (ADDED, "#8e617b", "#947032", "#687da8"),
            strict=True,
        ):
            ax.plot(np.arange(64), rates, label=label, color=color, linewidth=1.25)
        ax.set_title(f"{field} position", loc="left", fontsize=10)
        ax.tick_params(axis="x", labelbottom=True, labelsize=8)
        if np.any(coverage):
            ax.fill_between(np.arange(64), 0, 100, where=coverage == 0, color=".9", step="mid")
        else:
            ax.text(
                0.5,
                0.5,
                "No matched clean frames with this field in band",
                ha="center",
                transform=ax.transAxes,
                color="#495e68",
            )
        ax.set_ylim(0, 100)
        ax.grid(axis="y", alpha=0.17)
        ax.spines[["top", "right"]].set_visible(False)
    axes[1].set_ylabel("Share of matched clean in-band frames (%)")
    axes[-1].set(xlim=(64, -1), xlabel="Position bit index")
    axes[-1].set_xticks([63, 48, 32, 16, 0], ["MSB 63", "48", "32", "16", "LSB 0"])
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside lower center", ncols=4, frameon=False)
    source = evidence.get("source", {})
    tuning = source.get("center_hz")
    subtitle = f"  ·  {tuning / 1e6:.6f} MHz IF" if tuning else ""
    if source.get("tuning") == "xyz_direct_49_68":
        subtitle += "\n49.68 MHz RF bandwidth · nominal filter edges (uncalibrated)"
    axes[-1].set_xlabel(
        "Position bit index\n24-byte layout hypothesis · both phase readers agree · "
        "each placement tested against the other three" + subtitle,
        fontsize=9,
    )
    return fig


def render(output, evidence):
    duration = evidence.get("source", {}).get("duration_s", 1.0)
    span = "1 s" if duration == 1.0 else f"{duration * 1000:g} ms"
    for name, title, make in (
        (
            TIMING,
            "Original and additional frame starts",
            lambda: _timing(evidence["clocks"], duration),
        ),
        (
            CONFIDENCE,
            "Random-held forecasts and corroborated readings",
            lambda: _confidence(evidence["clocks"]),
        ),
        (DIRECT, "Conditional direct XYZ signs by placement", lambda: _direct(output, evidence)),
    ):
        fig = make()
        heading = f"{title}\nFULLSAMP04 · {evidence['recording']} · {span}"
        fig.suptitle(heading, fontsize=12)
        try:
            fig.savefig(output / name, dpi=145, metadata={"Title": heading})
        finally:
            plt.close(fig)
