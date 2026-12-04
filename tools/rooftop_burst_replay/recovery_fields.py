"""Publish receiver evidence at each physical field position and frame opportunity."""

import csv

import numpy as np
from matplotlib import colormaps
from matplotlib.colors import ListedColormap
from matplotlib.figure import Figure

from leo.contracts.starlink_frequency import channel_center_if_hz, channel_from_id_if, id_if_hz
from tools.rooftop_burst_replay import channel_reference, layout_evidence, xy_motion
from tools.rooftop_burst_replay.field_soft import (
    BASE,
    LAYOUT,
    LENGTHS,
    RECORD_OFFSETS,
    fields,
    record_soft,
)
from tools.rooftop_burst_replay.payload import wide


def _field_bins(directory_bytes):
    return {
        key: fields.DATA[BASE + 8 * directory_bytes + offsets]
        for key, offsets in RECORD_OFFSETS.items()
    }


def tuning(actual_if):
    channel = channel_from_id_if(actual_if)
    spacing = channel_reference.SPACING
    carrier = channel_center_if_hz(channel)
    tones = {
        key: (carrier + (bins + 0.5) * spacing).tolist()
        for key, bins in _field_bins(LAYOUT).items()
    }
    return dict(
        channel=channel,
        requested_if_hz=id_if_hz(channel),
        actual_if_hz=actual_if,
        sample_rate_hz=60_000_000,
        directory_bytes=LAYOUT,
        field_if_hz_lsb_first=tones,
        reference_passband_offsets_hz=list(fields.MEASURED_EDGES),
    )


def layout_tuning(actual_if, aperture, tracks):
    """Map every documented directory size at the actual IF and measured strict CFOs."""
    channel = channel_from_id_if(actual_if)
    if aperture is None:
        aperture = wide.marker_aperture(actual_if, *fields.MEASURED_EDGES)
    carrier = channel_center_if_hz(channel)
    offsets = [
        s["target"]["cfo_hz"]
        for track in tracks
        for s in track["slots"]
        if s.get("target") and s["target"]["accepted"]
    ]
    values = np.unique(offsets or [0.0])[:, None]
    rows = []
    for length in LENGTHS:
        metrics = {}
        for field, bins in _field_bins(int(length)).items():
            centers = carrier + (bins + 0.5) * channel_reference.SPACING
            widths = aperture.covered(bins, values).sum(axis=1)
            metrics[field] = dict(
                first_if_hz=float(centers[0]),
                last_if_hz=float(centers[-1]),
                min_visible=int(widths.min()),
                max_visible=int(widths.max()),
            )
        rows.append(dict(directory_bytes=int(length), fields=metrics))
    return dict(
        basis="strict_frame_offsets" if offsets else "nominal_only",
        strict_frames=len(offsets),
        received_offset_hz=[float(values[0, 0]), float(values[-1, 0])] if offsets else None,
        channel=channel,
        actual_if_hz=actual_if,
        rows=rows,
    )


def bitmask(values):
    return int.from_bytes(np.packbits(values, bitorder="little").tobytes(), "little")


def constant_bits(values, slots, burst, number, *, fold_labels=None):
    """Test each observable bit against constant signs estimated on other random frames."""
    if fold_labels is not None:
        fold_labels = np.asarray(fold_labels)
        if (
            fold_labels.shape != (len(xy_motion.SEEDS), len(slots))
            or not np.issubdtype(fold_labels.dtype, np.integer)
            or np.any((fold_labels < 0) | (fold_labels >= xy_motion.FOLDS))
        ):
            raise ValueError("expected one whole-frame fold label per seed and slot")
    width = values.shape[-1]
    supported = np.ones((4, width), dtype=bool)
    value_zero = np.full((4, width), True)
    value_one = np.full((4, width), True)
    if len(slots) < xy_motion.MIN_FRAMES:
        supported[:] = False
    else:
        paired = np.isfinite(values).all(axis=1)
        scores = np.where(paired[:, None, :], values, 0.0)
        for i, seed in enumerate(xy_motion.SEEDS):
            folds = (
                xy_motion.frame_folds(burst, number, slots, seed)
                if fold_labels is None
                else fold_labels[i]
            )
            for fold in range(4):
                held = folds == fold
                sign = np.sign(scores[~held].sum(axis=0))
                count = paired[held].sum(axis=0)
                mean = sign * scores[held].sum(axis=0) / np.maximum(count, 1)
                for arm in range(4):
                    others = [a for a in range(4) if a != arm]
                    supported[arm] &= (
                        (count >= 3) & (mean[arm] > 0) & (mean[arm] > mean[others].max(axis=0))
                    )
                value_zero &= sign > 0
                value_one &= sign < 0
    supported &= value_zero | value_one
    return dict(
        zero_indices=np.flatnonzero(supported[0] & value_zero[0]).tolist(),
        one_indices=np.flatnonzero(supported[0] & value_one[0]).tolist(),
        control_supported_indices=[np.flatnonzero(b).tolist() for b in supported[1:]],
    )


def target_matrix(reader, track, observations):
    count = len(track["slots"])
    out = {k: np.full((count, len(v)), np.nan) for k, v in RECORD_OFFSETS.items()}
    covered = {k: np.zeros(shape.shape, dtype=bool) for k, shape in out.items()}
    slots = observations["slot"]
    measured = np.zeros(count, dtype=bool)
    measured[slots] = True
    for k in out:
        out[k][slots] = observations["fields"][k][:, 0]
    lo, hi = channel_reference.FRACTIONAL_APERTURE
    for n, opportunity in enumerate(track["slots"]):
        event = opportunity.get("target")
        if not event:
            continue
        start, offset = event["sample_index"], event["cfo_hz"]
        visible = reader.arc.covered(fields.DATA, offset)
        for key, offsets in RECORD_OFFSETS.items():
            covered[key][n] = visible[BASE + 8 * LAYOUT + offsets]
        if measured[n] or start + lo < 0 or start + hi >= len(reader.samples):
            continue
        first = np.searchsorted(reader.rails, np.ceil(start + lo))
        last = np.searchsorted(reader.rails, np.floor(start + hi), side="right")
        if first == last:
            products = channel_reference.products(reader.samples, start, offset, reader.arc)
            if "layout_results" in observations:
                observations["layout_results"][n] = layout_evidence.assess(products, visible)
            for key, soft in record_soft(products[0], visible).items():
                out[key][n] = soft
    return out, covered


def timing_tiers(track, strict):
    return [
        "strict"
        if high
        else "no_pair"
        if row["target"] is None
        else "candidate"
        if row["target"]["accepted"]
        else "timing_only"
        for row, high in zip(track["slots"], strict, strict=True)
    ]


def write_frames(path, track, strict, matrices, covered, observed_slots, direct_records):
    keys = list(RECORD_OFFSETS)
    gated = {r["slot"]: r for r in direct_records}
    measured = set(map(int, observed_slots))
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(
            [
                "slot",
                "tier",
                "sample_index",
                "cfo_hz",
                "matched_controls",
                "gated_directory_bytes",
                *[f"{k}_coverage_hex" for k in keys],
                *[
                    f"{k}{b}_signed_evidence"
                    for k in keys
                    for b in range(len(RECORD_OFFSETS[k]) - 1, -1, -1)
                ],
            ]
        )
        tiers = timing_tiers(track, strict)
        for i, row in enumerate(track["slots"]):
            target = row["target"]
            writer.writerow(
                [
                    i,
                    tiers[i],
                    target["sample_index"] if target else "",
                    target["cfo_hz"] if target else "",
                    int(i in measured),
                    gated.get(i, {}).get("directory_bytes", ""),
                    *[
                        f"{bitmask(covered[k][i]):0{len(RECORD_OFFSETS[k]) // 4}x}"
                        if target
                        else ""
                        for k in keys
                    ],
                    *[
                        f"{v:.6f}" if np.isfinite(v) else ""
                        for k in keys
                        for v in matrices[k][i, ::-1]
                    ],
                ]
            )


def render(path, matrices, number, tiers):
    fig = Figure(figsize=(13, 5), layout="constrained")
    axes = fig.subplots(1, 5, width_ratios=[0.38, 1.6, 4, 4, 4], sharey=True)
    categories = ["no_pair", "timing_only", "candidate", "strict"]
    tier_cmap = ListedColormap(["#45494b", "#d2c8af", "#da915f", "#207567"])
    axes[0].imshow(
        [[categories.index(t)] for t in tiers],
        cmap=tier_cmap,
        vmin=-0.5,
        vmax=3.5,
        interpolation="nearest",
        aspect="auto",
    )
    axes[0].set(title="Gate", xticks=[])
    for ax, (key, values) in zip(axes[1:], matrices.items(), strict=True):
        # Keep all nominal opportunities visible, including dark gaps without usable IQ.
        cmap = colormaps["RdBu"].copy()
        cmap.set_bad("#45494b")
        image = ax.imshow(
            values[:, ::-1], aspect="auto", interpolation="nearest", cmap=cmap, vmin=-2, vmax=2
        )
        width = values.shape[1]
        ax.set(
            xticks=[0, width - 1],
            xticklabels=[f"{key.upper()}{width - 1}\nMSB", f"{key.upper()}0\nLSB"],
            title=key.upper(),
        )
    axes[0].set_ylabel("Nominal frame slot")
    fig.colorbar(
        image,
        ax=axes[1:],
        orientation="horizontal",
        shrink=0.62,
        label="Signed tone evidence   ·   − favors one, + favors zero   ·   grey = unavailable",
    )
    fig.suptitle(
        f"Clock {number} · raw ID and position tones · 24-byte directory\n"
        "Gate: green = strict, orange = candidate, sand = timing only, grey = no pair",
        fontsize=13,
    )
    fig.savefig(path, dpi=125)


def render_tuning(path, info, status):
    fig = Figure(figsize=(9, 3.25), layout="constrained")
    ax = fig.subplots()
    center = info["actual_if_hz"] / 1e6
    low, high = np.asarray(info["reference_passband_offsets_hz"]) / 1e6
    ax.axvspan(center + low, center + high, color="#e5edf1", label="Bench reference passband")
    ax.axvline(center, color="#485b67", lw=1, ls="--", label="Verified tuned IF")
    for y, (name, tones) in enumerate(info["field_if_hz_lsb_first"].items()):
        f = np.asarray(tones) / 1e6
        ax.vlines(f, y - 0.18, y + 0.18, color="#196a69", lw=1)
        ax.text(f[0] - 0.3, y, f"{name.upper()}0 LSB", ha="right", va="center", fontsize=8)
        ax.text(f[-1] + 0.3, y, f"{name.upper()}{len(f) - 1} MSB", va="center", fontsize=8)
    ax.set(
        xlabel="Nominal tone center before frequency correction (MHz IF)",
        xlim=(center - 27, center + 43),
        yticks=[],
        ylim=(3.65, -0.9),
    )
    ax.legend(loc="upper right", fontsize=8, frameon=False)
    ax.set_title(
        f"Channel {info['channel']} · {center:.6f} MHz IF · {status.replace('_', ' ')}", loc="left"
    )
    fig.savefig(path, dpi=120)


def render_held(path, motion):
    fig = Figure(figsize=(10, 4.6), layout="constrained")
    axes = fig.subplots(2, 1, sharex=False)
    for axis, (name, result) in zip(axes, motion["axes"].items(), strict=True):
        for k, label, col in (
            ("baseline", "FULLSAMP01", "#667482"),
            ("common", "Joint fit · same held tones", "#157771"),
            ("finer_common", "Fine motion · same held tones", "#a95718"),
            ("curved_common", "Earth-fixed curvature · same held tones", "#7551a4"),
        ):
            if k not in result:
                continue
            curve = np.asarray(result[k]["held_agreement_by_bit"])
            axis.plot(np.arange(64), curve, lw=1.3, color=col, label=label)
            supported = result[k]["supported_indices"]
            axis.scatter(supported, curve[supported], s=14, color=col, zorder=3)
        axis.axhline(0.5, color="#888", lw=0.7, ls="--")
        axis.set(xlim=(64, -1), ylim=(-0.03, 1.03), yticks=[0, 0.5, 1], ylabel=name + " agreement")
        ticks = [63, 52, 44, 36, 29, 20, 10, 0]
        axis.set_xticks(
            ticks, [name + "63 MSB", "52", "44", "36", "29", "20", "10", name + "0 LSB"]
        )
    axes[0].legend(loc="lower right", fontsize=8, ncols=2, frameon=False)
    title = "Randomly held frames · dots mark supported bits on common measurements"
    path_bits = motion.get("curved_forecast", {}).get("bit_indices_lsb0", [])
    if path_bits:
        title += (
            f"\nCurved bits {path_bits[0]}–{path_bits[-1]}"
            " · hard decisions from the finest training trajectory"
        )
    fig.suptitle(title)
    fig.savefig(path, dpi=125)
