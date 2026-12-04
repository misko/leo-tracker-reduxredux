"""Publish conditional directory placements using strict, randomly held-out clock frames."""

import json

import numpy as np

from leo.contracts.starlink_frequency import id_if_hz
from tools.rooftop_burst_replay import (
    channel_reference,
    layout_motion,
    layout_publication,
    layout_signature,
    linear_carrier,
    shoulder_z,
)


def render(path, frames, clock):
    from matplotlib import pyplot as plt
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from matplotlib.patches import Patch

    palette = ["#d9d9d9", "#98c6dd", "#eda981", "#17648c", "#af410f"]
    cmap = ListedColormap(palette)
    norm = BoundaryNorm(np.arange(6) - 0.5, len(palette))
    fig, panels = plt.subplots(
        1,
        4,
        sharey=True,
        figsize=(13.5, max(3.5, min(9, 2.4 + 0.25 * len(frames)))),
        layout="constrained",
        gridspec_kw={"width_ratios": [1, 4, 4, 4]},
    )
    try:
        for ax, (field, width) in zip(
            panels, (("id", 16), ("x", 64), ("y", 64), ("z", 64)), strict=True
        ):
            grid = np.zeros((len(frames), width), dtype=np.uint8)
            for row, frame in enumerate(frames):
                masks = {name: int(value, 16) for name, value in frame["proposed"][field].items()}
                for i, bit in enumerate(reversed(range(width))):
                    if masks["observed"] & (1 << bit):
                        grid[row, i] = (
                            1 + ((masks["ones"] >> bit) & 1) + 2 * ((masks["held"] >> bit) & 1)
                        )
            ax.imshow(grid, cmap=cmap, norm=norm, aspect="auto", interpolation="nearest")
            ax.set(
                title=field.upper(),
                xticks=[0, width - 1],
                xticklabels=[f"MSB {width - 1}", "LSB 0"],
            )
        tick = np.unique(np.linspace(0, len(frames) - 1, min(12, len(frames))).astype(int))
        panels[0].set(
            yticks=tick,
            yticklabels=[f"{frames[i]['slot']} / {frames[i]['directory_bytes']} B" for i in tick],
            ylabel="Frame slot / proposed length",
        )
        fig.suptitle(f"Clock {clock} · direct RF signs at proposed directory placements")
        labels = ("No sign", "0", "1", "0 on unused carrier parity", "1 on unused carrier parity")
        fig.legend([Patch(color=c) for c in palette], labels, loc="outside lower center", ncols=5)
        fig.savefig(path, dpi=125)
    finally:
        plt.close(fig)


def publish(
    staging,
    rows,
    source,
    burst_id,
    channel,
    clock,
    nominal,
    competing_events,
    arc,
    *,
    held_forecasts=None,
    trajectory_geometry=None,
    comparison_lengths=None,
):
    selected = layout_publication.clean_apertures(rows, competing_events)
    if len(selected) < layout_signature.MIN_FRAMES:
        return None
    slots = np.array([r["slot"] for r in selected], dtype=int)
    folds = linear_carrier.frame_folds(nominal, burst_id, clock)[slots]
    scored = layout_signature.assess(np.stack([r["resources"] for r in selected]), slots, folds)
    if scored["status"] != "analyzed":
        return None
    frames = scored.pop("frames")
    metadata = {r["slot"]: r for r in selected}
    for frame in frames:
        r = metadata[frame["slot"]]
        frame.update({k: r[k] for k in ("sample_index", "cfo_hz", "control_offsets_samples")})
        if comparison_lengths is not None:
            comparison_lengths[frame["slot"]] = frame["directory_bytes"]
    stem = f"clock-{clock:02d}-layout-signature"
    summary = dict(**scored, artifact=stem + ".json")
    motion = layout_motion.attach(frames, metadata, held_forecasts)
    if motion:
        if trajectory_geometry is not None:
            motion["geometry"] = trajectory_geometry
        motion["plot"] = stem + "-motion.png"
        layout_motion.render(staging / motion["plot"], frames, clock)
        summary["motion_check"] = motion
    if frames:
        summary["plot"] = stem + ".png"
        render(staging / summary["plot"], frames, clock)
    document = dict(
        schema="leo.rooftop-layout-signature/v1",
        method="random-held-directory-signature-v1",
        manifest_sha256=source["manifest_sha256"],
        iq_sha256=source["iq_sha256"],
        burst_id=burst_id,
        sample_rate_hz=source["sample_rate_hz"],
        center_hz=source["center_hz"],
        channel=channel,
        requested_if_hz=id_if_hz(channel),
        clock=clock,
        origin="strict",
        demodulator=channel_reference.SELECTED_MODE,
        guarded_edges_hz=list(arc.bounds),
        shoulder_edges_hz=[-shoulder_z.EDGE, shoulder_z.EDGE],
        carrier_edge_margin_hz=shoulder_z.EDGE_GUARD_HZ + channel_reference.SPACING / 2,
        cutoff=layout_signature.CUTOFF,
        model_weight="uncalibrated",
        bit_order=(
            "Masks use hexadecimal, LSB 0. Observed marks measured RF signs. "
            "Ones marks negative descrambled projections. Held marks the carrier parity "
            "unused by the primary selector."
        ),
        timing=(
            "Original strict start and fitted CFO, shared by target, following symbol "
            "and both displaced apertures."
        ),
        fold_method=linear_carrier.METHOD,
        overlap_excluded=len(rows) - len(selected),
        summary=summary,
        frames=frames,
    )
    (staging / summary["artifact"]).write_text(
        json.dumps(document, allow_nan=False, separators=(",", ":")) + "\n"
    )
    return summary
