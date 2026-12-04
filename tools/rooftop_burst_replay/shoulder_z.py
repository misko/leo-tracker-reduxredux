"""Measure additional Z tones on the calibrated 60 MS/s ID-view analog shoulder."""

import json
from dataclasses import replace

import numpy as np

from leo.contracts.starlink_frequency import id_if_hz
from tools.rooftop_burst_replay import channel_reference as ref
from tools.rooftop_burst_replay import field_soft, layout_evidence, layout_publication, xy_motion

# isort: split
from recover_xyz import EDGE_GUARD_HZ  # noqa: E402

EDGE = 27_000_000
Z_CARRIERS = ref.DATA[field_soft.BASE + 8 * field_soft.LAYOUT + field_soft.RECORD_OFFSETS["z"]]
PILOTS = ("target", "displaced_342us", "displaced_620us")
PLACEMENTS = ("target", "following_symbol", *PILOTS[1:])


def wide_products(arc, grids, cfo):
    """Read wide joint129 apertures using the same FFTs as the guarded receiver."""
    wide = replace(arc, low=-EDGE, high=EDGE)
    physical = int(np.floor(arc.center_bin)) + np.arange(-128, 128)
    valid = wide.covered(physical, cfo) & (abs(ref.SSS[physical % 1024]) > 0)
    mask = wide.covered(ref.DATA, cfo)
    return wide, physical, valid, mask, placement_products(grids, valid, mask, ref.SELECTED_MODE)


def placement_products(grids, valid, mask, mode):
    """Project both known-symbol apertures on the same four physical measurements."""
    target, early, late = [ref.masked_products((*grid[:-1], valid), mask, mode) for grid in grids]
    return np.stack(
        (target[0], target[1] * layout_evidence.FOLLOWING_CORRECTION, early[0], late[0])
    )


def measure(arc, grids, start, cfo, shifts, slot, *, wide_view=None):
    wide, physical, valid, mask, four = (
        wide_products(arc, grids, cfo) if wide_view is None else wide_view
    )
    base = arc.covered(Z_CARRIERS, cfo)
    extra = wide.covered(Z_CARRIERS, cfo) & ~base
    bits = np.flatnonzero(extra)
    if not len(bits):
        return None
    offsets = (physical - arc.center_bin) * ref.SPACING + cfo
    anchor = valid & (offsets >= 20e6) & (offsets < 22e6)
    if anchor.sum() < 5:
        return None
    z_offsets = (Z_CARRIERS[bits] - arc.center_bin) * ref.SPACING + cfo
    soft = field_soft.record_soft(four, mask)["z"][:, bits]
    measurements = {
        name: [float(f"{v:.7g}") if np.isfinite(v) else None for v in values]
        for name, values in zip(PLACEMENTS, soft, strict=True)
    }
    pilot_scores = {}
    for arm, grid in zip(PILOTS, grids, strict=True):
        channel = grid[0]
        phase = np.mean(channel[anchor])
        pilot_scores[arm] = {}
        for label, carriers in (("guarded", Z_CARRIERS[base]), ("shoulder", Z_CARRIERS[extra])):
            idx = carriers - physical[0]
            idx = idx[(idx >= 0) & (idx < len(physical))]
            idx = idx[valid[idx] & ~anchor[idx]]
            directed = channel[idx] * phase.conj()
            valid_phase = np.isfinite(directed) & (abs(directed) > 0)
            pilot_scores[arm][label] = [
                int((directed.real[valid_phase] > 0).sum()),
                int(valid_phase.sum()),
            ]
    if not any(v is not None for v in measurements["target"]):
        return None
    return dict(
        slot=slot,
        sample_index=float(start),
        cfo_hz=float(cfo),
        control_offsets_samples=[int(x) for x in shifts],
        guarded_z_indices=np.flatnonzero(base).tolist(),
        shoulder_z_indices=bits.tolist(),
        received_offsets_hz=z_offsets.tolist(),
        received_if_hz=(arc.capture_center + z_offsets).tolist(),
        soft_zero_positive=measurements,
        sss_matches_tested=pilot_scores,
    )


def render(path, rows, bits, slots, clock):
    from matplotlib import pyplot as plt

    matrix = np.full((slots, len(bits)), np.nan)
    for row in rows:
        matrix[row["slot"], np.searchsorted(bits, row["shoulder_z_indices"])] = [
            np.nan if v is None else v for v in row["soft_zero_positive"]["target"]
        ]
    fig, ax = plt.subplots(figsize=(8, 5.5), layout="constrained")
    try:
        cmap = plt.colormaps["RdBu"].with_extremes(bad="#dddddd")
        im = ax.imshow(matrix, cmap=cmap, vmin=-2, vmax=2, aspect="auto", interpolation="nearest")
        ax.set(
            xticks=np.arange(len(bits)),
            xticklabels=bits,
            xlabel="Z bit index · "
            + " · ".join(
                label if bit in bits else label + " outside this view"
                for bit, label in ((0, "LSB 0"), (63, "MSB 63"))
            ),
            ylabel="Clock frame slot",
            title=f"Clock {clock} · Z shoulder measurements\n"
            "Assumed 24-byte directory · gray cells have no measurement",
        )
        fig.colorbar(im, ax=ax, label="Bounded RF evidence (negative favors 1, positive favors 0)")
        fig.savefig(path, dpi=125)
    finally:
        plt.close(fig)


def pilot_counts(rows):
    return {
        arm: np.sum([r["sss_matches_tested"][arm]["shoulder"] for r in rows], axis=0).tolist()
        for arm in PILOTS
    }


def exceeds_controls(pilots):
    counts = [pilots[a] for a in PILOTS]
    return all(n > 0 for _, n in counts) and counts[0][0] / counts[0][1] > max(
        0.5, *(m / n for m, n in counts[1:])
    )


def publish(staging, rows, source, channel, clock, slots, competing_events, arc):
    # Strict controls can differ from expanded-clock controls, so check the
    # actual three apertures used here before publishing any RF evidence.
    selected = layout_publication.clean_apertures(rows, competing_events)
    if not selected:
        return None
    bits = sorted({i for row in selected for i in row["shoulder_z_indices"]})
    pilots = pilot_counts(selected)
    positive = exceeds_controls(pilots)
    groups = []
    if len(selected) >= 8:
        labels = xy_motion.frame_folds(
            source["manifest_sha256"], clock, [r["slot"] for r in selected], xy_motion.SEED
        )
        groups = [
            pilot_counts([selected[j] for j in np.flatnonzero(labels == i)]) for i in range(4)
        ]
    stem = f"clock-{clock:02d}-shoulder-z"
    summary = dict(
        artifact=stem + ".json",
        frames=len(selected),
        measurements=sum(
            v is not None for r in selected for v in r["soft_zero_positive"]["target"]
        ),
        bit_indices_lsb0=bits,
        sss_matches_tested=pilots,
        target_exceeds_controls=positive,
        matching_groups=sum(exceeds_controls(g) for g in groups),
        tested_groups=len(groups),
    )
    if positive and summary["matching_groups"] == 4:
        summary["plot"] = stem + ".png"
        render(staging / summary["plot"], selected, bits, slots, clock)
    doc = dict(
        schema="leo.rooftop-z-shoulder/v1",
        source_manifest_sha256=source["manifest_sha256"],
        source_iq_sha256=source["iq_sha256"],
        sample_rate_hz=source["sample_rate_hz"],
        center_hz=source["center_hz"],
        requested_if_hz=id_if_hz(channel),
        channel=channel,
        clock=clock,
        origin="strict",
        assumed_directory_bytes=field_soft.LAYOUT,
        guarded_edges_hz=list(arc.bounds),
        shoulder_edges_hz=[-EDGE, EDGE],
        carrier_edge_margin_hz=EDGE_GUARD_HZ + ref.SPACING / 2,
        passband_basis="60 MS/s matched-reference sweep; rooftop transfer assumed",
        anchor_offsets_hz=[20_000_000, 22_000_000],
        demodulator=ref.SELECTED_MODE,
        placements=list(PLACEMENTS),
        overlap_excluded=len(rows) - len(selected),
        random_frame_groups_sss=groups,
        summary=summary,
        frames=selected,
    )
    (staging / summary["artifact"]).write_text(
        json.dumps(doc, allow_nan=False, separators=(",", ":")) + "\n"
    )
    return summary
