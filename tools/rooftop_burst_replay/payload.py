"""Read the frozen ID and XYZ fields on measured integer and fractional frame starts."""

import sys
from pathlib import Path

import numpy as np

REPORTS = Path(__file__).resolve().parents[2] / "reports"
sys.path.insert(0, str(REPORTS / "2026_11_29_rooftop_fine_doppler"))
from payload_fractional import HALF_WIDTH, FractionalFields  # noqa: E402
from payload_replay import fields, native_rows, wide  # noqa: E402

# Match the archived 24-burst search when comparing coordinate sign-test probabilities.
CAMPAIGN_FAMILY = 24


def frame_groups(slots):
    """Keep integer seeds distinct from their remeasured fractional-window counterparts."""
    groups = {label: [] for label in ("seeds", "recovered", "new", "overlap")}
    for slot in slots:
        seed = slot["seed"]
        if seed is not None:
            groups["seeds"].append(seed)
        refined = slot["target"]
        if refined is not None and refined["accepted"]:
            groups["recovered"].append(refined)
            groups["new" if seed is None else "overlap"].append(refined)
    return {label: native_rows(rows) for label, rows in groups.items()}


def measure(rows, narrow, reader, family_size):
    starts = np.array([row["sample_index"] for row in rows], dtype=float)
    cfos = np.array([row["cfo_hz"] for row in rows], dtype=float)
    full_id = wide.evaluate(narrow, starts, cfos, 0, len(narrow))
    full_id.pop("control_and_target_fits", None)  # full_id.decision retains the control verdicts
    nsamples = len(reader.samples)
    eligible = [
        row
        for row in rows
        if row["sample_index"] + fields.T.min() >= HALF_WIDTH
        and row["sample_index"] + fields.T.max() + HALF_WIDTH < nsamples
    ]
    layouts = reader.layouts(eligible)
    single = dict(
        tested_frames=len(eligible),
        excluded_at_boundary=len(rows) - len(eligible),
        marker_passes=sum(r["layout_supported"] for r in layouts),
        axis_passes={
            a: sum(r["axes"].get(a, {}).get("conditional_axis_quality", False) for r in layouts)
            for a in "XYZ"
        },
        best_layout24_axis_phase={
            a: max(
                (
                    r["axes"][a]["phase_projection"]
                    for r in layouts
                    if r["directory_bytes"] == 24
                    and r["axes"].get(a, {}).get("phase_projection") is not None
                ),
                default=None,
            )
            for a in "XYZ"
        },
    )
    stacked = reader.stack(rows, family_size)
    stacked["family_size"] = family_size
    stacked["strongest_by_axis"] = {
        a: max(
            (d for d in stacked["decisions"] if d["axis"] == a),
            key=lambda d: d["margin"],
            default=None,
        )
        for a in "XYZ"
    }
    key = "id_linked_stack" if full_id.get("low15") is not None else "unattributed_stack"
    return {"detections": len(rows), "full_id": full_id, "single_frame": single, key: stacked}


def analyze(directory, iq_pairs, source, tracks, *, family_size=CAMPAIGN_FAMILY):
    """Return independently gated payload evidence for each measured clock in a verified burst."""
    if family_size < max(1, len(tracks)):
        raise ValueError("coordinate-test family must cover every searched clock")
    if not tracks:
        return []
    iq = iq_pairs[:, 0].astype("float32") + 1j * iq_pairs[:, 1].astype("float32")
    narrow = wide.virtual_receiver(iq, source["center_hz"], wide.mr.RATE, wide.mr.SYNC_BW)
    reader = FractionalFields(iq, iq_pairs, source, Path(directory))
    return [
        {
            label: measure(rows, narrow, reader, family_size)
            for label, rows in frame_groups(track["slots"]).items()
        }
        for track in tracks
    ]
