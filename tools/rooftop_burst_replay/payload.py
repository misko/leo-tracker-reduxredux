"""Read the frozen ID and XYZ fields on measured integer and fractional frame starts."""

import sys
from pathlib import Path

import numpy as np

from . import coordinate_stack, random_id

REPORTS = Path(__file__).resolve().parents[2] / "reports"
sys.path.insert(0, str(REPORTS / "2026_11_29_rooftop_fine_doppler"))
from payload_fractional import HALF_WIDTH, FractionalFields  # noqa: E402
from payload_replay import fields, wide  # noqa: E402
from payload_replay import xyz as xyz  # noqa: E402

# Match the archived 24-burst search when comparing coordinate sign-test probabilities.
CAMPAIGN_FAMILY = 24


def frame_groups(slots):
    """Keep integer seeds distinct from their remeasured fractional-window counterparts."""
    groups = {label: [] for label in ("seeds", "recovered", "new", "overlap")}
    if [r["slot"] for r in slots] != list(range(len(slots))):
        raise ValueError("Expected a contiguous physical frame-slot grid")
    for slot in slots:
        identity = dict(slot=slot["slot"], fold=slot["fold"])
        seed = slot["seed"]
        if seed is not None:
            groups["seeds"].append({**seed, **identity})
        refined = slot["target"]
        if refined is not None and refined["accepted"]:
            frame = {**refined, **identity}
            groups["recovered"].append(frame)
            groups["new" if seed is None else "overlap"].append(frame)
    for rows in groups.values():
        starts = [r["sample_index"] for r in rows]
        if np.any(np.diff(starts) <= 0) or any(not float(8 * s).is_integer() for s in starts):
            raise ValueError("Expected unique ordered frame starts on the eighth-sample grid")
    return groups


def measure(rows, narrow, reader, family_size, burst_key, clock_number):
    starts = np.array([row["sample_index"] for row in rows], dtype=float)
    cfos = np.array([row["cfo_hz"] for row in rows], dtype=float)
    full_id = random_id.evaluate(
        narrow, starts, cfos, [r["slot"] for r in rows], burst_key, clock_number
    )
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
    stacked = coordinate_stack.measure(reader, rows, family_size)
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
            label: measure(rows, narrow, reader, family_size, Path(source["path"]).name, number)
            for label, rows in frame_groups(track["slots"]).items()
        }
        for number, track in enumerate(tracks, 1)
    ]
