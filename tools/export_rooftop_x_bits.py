"""Export one row of 64 candidate X bits per synchronized frame from a verified rooftop burst."""

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from tools.rooftop_burst_replay import channel_reference, linear_carrier  # noqa: E402
from tools.rooftop_burst_replay.payload import HALF_WIDTH, FractionalFields, fields  # noqa: E402
from tools.rooftop_burst_replay.x_table_view import write_view  # noqa: E402

# isort: split
# The frozen payload reader installs the import paths for the scientific modules.
from layout_probe import coordinate_phasors  # noqa: E402
from payload_fractional import xyz  # noqa: E402

LAYOUT = 24
PHASE_ESTIMATORS = ("single", "sss-17", "joint-129")


def frame_events(doc, track):
    if "synchronization" in doc:
        synchronization = doc["synchronization"]
        tracks = synchronization["tracks"]
        if not 1 <= track <= len(tracks):
            raise ValueError("requested frame clock is unavailable in the replay")
        slots = tracks[track - 1]["slots"]
        if synchronization.get("holdout", {}).get("method") == linear_carrier.METHOD:
            method = "Three arrival times per frame and linear carrier fitted on other random folds"
        else:
            method = "Three arrival times per frame and a constant carrier fitted on other quarters"
        targets = [(s["slot"], s["target"]) for s in slots]
    elif "slots" in doc and doc.get("sample_factor") == 8 and doc.get("cfo_step_hz") == 250:
        if track != 1:
            raise ValueError("the fine-search ledger contains one frame clock")
        method = "Per-frame fractional arrival time and 250 Hz carrier search"
        targets = [(s["slot"], s["target"]["fine"]) for s in doc["slots"]]
    else:
        raise ValueError("expected an offline replay or an eighth-sample fine-search ledger")
    selected = [(k, t) for k, t in targets if t is not None and t["accepted"]]
    return method, selected


def bit_measurements(products, available):
    """Return signed unit projections for the expected and following symbols, X0 first."""
    unit = products / np.maximum(abs(products), 1e-20)
    x = coordinate_phasors(unit, LAYOUT)[:, 0]
    sites = fields.BASE + 8 * LAYOUT + fields.AXES[0]
    valid = available[sites] & (abs(products[:, sites]) > 1e-20)
    return np.where(valid & np.isfinite(x), np.clip(x.real, -1.0, 1.0), np.nan)


def control_ranks(target, wrong_symbol, folds, clean):
    """Per-bit empirical percentiles against clean wrong symbols on other random frames."""
    out = np.full_like(target, np.nan)
    for fold in np.unique(folds):
        held = folds == fold
        for j in range(target.shape[1]):
            control = wrong_symbol[~held & clean, j]
            control = np.sort(control[np.isfinite(control)])
            test = held & np.isfinite(target[:, j])
            if not control.size:
                continue
            values = target[test, j]
            left = np.searchsorted(control, values, side="left")
            right = np.searchsorted(control, values, side="right")
            out[test, j] = 50.0 * (left + right) / len(control)
    return out


def matched_ranks(products, valid):
    """Rank measured X tones by absolute in-phase matched product, strongest first."""
    projection = coordinate_phasors(products, LAYOUT)[0, 0].real
    measured = np.isfinite(projection) & valid
    strongest_first = -abs(projection[measured])
    ranks = np.zeros(64, dtype=int)
    ranks[measured] = 1 + np.searchsorted(np.sort(strongest_first), strongest_first)
    return ranks


def extract(
    reader,
    events,
    rate,
    *,
    include_signed_controls=False,
    phase_estimator="single",
    rank_by_amplitude=False,
    burst_key="in-memory",
    clock_number=1,
):
    if phase_estimator not in PHASE_ESTIMATORS:
        raise ValueError(f"unknown phase estimator {phase_estimator!r}")
    starts = [target["sample_index"] for _, target in events]
    size = len(reader.samples)
    lo, hi = int(fields.T.min()) - HALF_WIDTH, int(fields.T.max()) + HALF_WIDTH
    if phase_estimator == "joint-129":
        lo, hi = channel_reference.FRACTIONAL_APERTURE
    plan = xyz.soft.window_plan(starts, size, rate, aperture=(lo, hi), num_blocks=1)
    clean = xyz.clean_apertures(plan, reader.rails)
    clean_target = xyz.clean_apertures({s: (0, ()) for s in starts}, reader.rails)
    rows = []
    signed = np.full((len(events), 2, 64), np.nan)
    strength_ranks = np.zeros((len(events), 64), dtype=int) if rank_by_amplitude else None
    slots = np.array([k for k, target in events], dtype=int)
    if np.any(slots < 0) or len(np.unique(slots)) != len(slots):
        raise ValueError("Expected one observation per distinct physical slot")
    from tools.rooftop_burst_replay import xy_motion

    folds = xy_motion.frame_folds(burst_key, clock_number, slots, xy_motion.SEED)
    for i, (slot, target) in enumerate(events):
        s, cfo = target["sample_index"], target["cfo_hz"]
        row = dict(
            frame_slot=slot,
            control_fold=int(folds[i]),
            time_ms=s * 1000 / rate,
            sample_index=s,
            cfo_hz=cfo,
            pss=target["sync"][0],
            sss=target["sync"][1],
            raw_x_hex=None,
            x_bits_measured=0,
            target_guard_clipped=s not in clean_target,
            stack_eligible=s in clean,
            record_marker_passed=None,
            x_phase_passed=None,
            x_phase_coherence=None,
            wrong_symbol_x_coherence=None,
        )
        rows.append(row)
        if s + lo < 0 or s + hi >= size:
            continue
        if phase_estimator == "single":
            products = fields.products(reader.samples, s, cfo, reader.arc.center_bin)
        else:
            products = channel_reference.products(
                reader.samples, s, cfo, reader.arc, mode=phase_estimator
            )
        available = reader.arc.covered(fields.DATA, cfo)
        signed[i] = bit_measurements(products, available)
        if strength_ranks is not None:
            strength_ranks[i] = matched_ranks(products, np.isfinite(signed[i, 0]))
        row["x_bits_measured"] = int(np.isfinite(signed[i, 0]).sum())
        layouts = fields.all_layouts(products, available)
        layout = next(r for r in layouts if r["directory_bytes"] == LAYOUT)
        row["record_marker_passed"] = layout["layout_supported"]
        axis = layout["axes"].get("X")
        if axis is None:
            continue
        row.update(
            x_phase_passed=axis["conditional_axis_quality"],
            x_phase_coherence=axis["phase_projection"],
            wrong_symbol_x_coherence=axis["wrong_symbol_phase_projection"],
        )
        if row["x_bits_measured"] == 64:
            word = f"{fields.pack_u64(signed[i, 0] < 0):016x}"
            if word != axis["raw_word"]:
                raise ValueError("per-bit signs disagree with the frozen single-frame reader")
            row["raw_x_hex"] = "0x" + word
    score, wrong = abs(signed[:, 0]), abs(signed[:, 1])
    ranks = control_ranks(score, wrong, folds, np.array([s in clean for s in starts], dtype=bool))
    for i, row in enumerate(rows):
        for j in reversed(range(64)):
            key = f"x{j:02}"
            row[key + "_bit"] = int(signed[i, 0, j] < 0) if np.isfinite(score[i, j]) else None
            row[key + "_phase_score"] = float(score[i, j]) if np.isfinite(score[i, j]) else None
            row[key + "_control_percentile"] = (
                float(ranks[i, j]) if np.isfinite(ranks[i, j]) else None
            )
            if include_signed_controls:
                control = signed[i, 1, j]
                row[key + "_wrong_symbol_signed"] = float(control) if np.isfinite(control) else None
            if strength_ranks is not None:
                row[key + "_matched_rank"] = int(strength_ranks[i, j]) or None
    return rows, score, wrong


def run(ledger, output, track=1, *, phase_estimator="single", rank_by_amplitude=False):
    content = ledger.read_bytes()
    doc = json.loads(content)
    directory = Path(doc["source"]["path"])
    if output.resolve().is_relative_to(directory.resolve()) or output.resolve().is_relative_to(
        "/mnt/qnap01"
    ):
        raise ValueError("choose a local output directory outside the read-only capture")
    method, events = frame_events(doc, track)
    if phase_estimator != "single":
        method = f"{method}, phase estimator {phase_estimator}"
    if not events:
        raise ValueError("the selected clock has no accepted frame starts")
    pairs, source = fields.read_science(directory)
    if source != doc["source"]:
        raise ValueError("the synchronization ledger and verified IQ differ")
    iq = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    reader = FractionalFields(iq, pairs, source, directory)
    rows, score, wrong = extract(
        reader,
        events,
        source["sample_rate_hz"],
        burst_key=directory.name,
        clock_number=track,
        phase_estimator=phase_estimator,
        rank_by_amplitude=rank_by_amplitude,
    )
    output.mkdir(parents=True, exist_ok=True)
    with (output / "x-bits.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    write_view(output / "x-bits.html", rows, observation=directory.name, method=method)
    summary = dict(
        method=method,
        control_percentile_split="Random frames within this recording (CSV column control_fold).",
        track=track,
        layout_bytes=LAYOUT,
        source=source,
        ledger_sha256=hashlib.sha256(content).hexdigest(),
        frames=len(rows),
        measured_bit_cells=int(np.isfinite(score).sum()),
        record_marker_passes=sum(r["record_marker_passed"] is True for r in rows),
        x_phase_passes=sum(r["x_phase_passed"] is True for r in rows),
        stack_eligible=sum(r["stack_eligible"] for r in rows),
        target_guard_clipped=sum(r["target_guard_clipped"] for r in rows),
    )
    if rank_by_amplitude:
        summary["matched_rank"] = "Per frame, rank 1 has the largest absolute in-phase X product."
    for key, values in (("target", score), ("wrong_symbol", wrong)):
        v = values[np.isfinite(values)]
        summary[key] = dict(
            count=len(v),
            median_phase_score=float(np.median(v)) if len(v) else None,
            count_score_at_least_099=int(np.count_nonzero(v >= 0.99)),
        )
    (output / "metrics.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path, help="analysis.json or fine_sync_fractional.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--track", type=int, default=1, help="one-based clock number")
    parser.add_argument("--phase-estimator", choices=PHASE_ESTIMATORS, default="single")
    parser.add_argument(
        "--rank-by-amplitude",
        action="store_true",
        help="Include a within-frame X bit rank using phase and amplitude (1 = strongest).",
    )
    args = parser.parse_args()
    stats = run(
        args.ledger,
        args.output,
        args.track,
        phase_estimator=args.phase_estimator,
        rank_by_amplitude=args.rank_by_amplitude,
    )
    print(f"{stats['measured_bit_cells']} X bit measurements from {stats['frames']} frame starts")
