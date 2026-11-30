"""Read candidate first-record ID and coordinate fields at native preamble epochs."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
    str(HERE.parent / p)
    for p in ("2026_11_29_rooftop_id_200ms", "2026_11_29_wide_xyz_layout_probe")
]
from compare_id import SOURCE_RATE, read_science  # noqa: E402
from layout_probe import (  # noqa: E402
    AXES,
    BASE,
    CONTROL_CELLS,
    DATA,
    LENGTHS,
    MEASURED_EDGES,
    MIN_AXIS_BITS,
    MIN_AXIS_PHASE,
    MIN_SYMBOL_MARGIN,
    T,
    aperture,
    evaluate_frame,
    marker_report,
    pack_u64,
    products,
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def masks(covered, length):
    first = BASE + length * 8
    return {
        "id_low15": f"{pack_u64(covered[first + np.arange(11, 26)]):04x}",
        **{
            a: f"{pack_u64(covered[first + bits]):016x}"
            for a, bits in zip("XYZ", AXES, strict=True)
        },
    }


def all_layouts(values, available):
    layouts = evaluate_frame(values, available)
    tested = {row["directory_bytes"] for row in layouts}
    for length in LENGTHS:
        if length in tested:
            continue
        # An ID may still be visible when all three coordinates are outside the passband.
        marker, words = marker_report(values[0], available, length)
        controls = {
            name: marker_report(values[symbol], available, length, shift)[0]
            for name, symbol, shift in CONTROL_CELLS
        }
        layouts.append(
            dict(
                directory_bytes=length,
                marker=marker,
                marker_controls=controls,
                layout_supported=words is not None
                and all(control["status"] == "marker_failed" for control in controls.values()),
                axes={},
            )
        )
    if sum(row.get("layout_ambiguous", False) or row["layout_supported"] for row in layouts) > 1:
        for row in layouts:
            row["layout_ambiguous"] = row.get("layout_ambiguous", False) or row["layout_supported"]
            row["layout_supported"] = False
    # Squaring the unit products cancels binary sign. The magnitude also cancels
    # a common phase error, so a failed fixed-winding check can be interpreted.
    squared = (values / np.maximum(abs(values), 1e-20)) ** 2
    for row in layouts:
        length = row["directory_bytes"]
        row["geometry_masks"] = masks(available, length)
        for label, bits in zip("XYZ", AXES, strict=True):
            if label in row["axes"]:
                sites = BASE + length * 8 + bits
                sites = sites[available[sites]]
                row["axes"][label]["phase_invariant_concentration"] = (
                    float(abs(np.mean(squared[0, sites]))) if len(sites) else None
                )
    return layouts


def burst(directory, sync_file):
    samples, source = read_science(directory)
    sync_bytes = sync_file.read_bytes()
    sync = json.loads(sync_bytes)
    if sync["source"] != source or len(sync["sync_rows"]) != sync["sync_pairs"]:
        raise ValueError("wide sync and verified science refills differ")
    arc = aperture(SOURCE_RATE, source["center_hz"], 1_325_000_000, 56_000_000, *MEASURED_EDGES)
    if arc.shift:
        raise ValueError("expected native fixed receiver aperture")
    raw = samples[:, 0].astype("float32") + 1j * samples[:, 1].astype("float32")
    rows = []
    for r in sync["sync_rows"]:
        start, cfo = r["sample_index"], r["cfo_hz"]
        row = dict(
            native_sample=start,
            hardware_sample=source["first_sample_sequence"] + start,
            cfo_hz=cfo,
            sync=r["sync"],
        )
        if start < 0 or start + T.max() >= len(raw):
            rows.append(dict(**row, status="window_outside_burst", layouts=[]))
            continue
        available = arc.covered(DATA, cfo)
        layouts = all_layouts(products(raw, start, cfo, arc.center_bin), available)
        rows.append(dict(**row, status="scored", layouts=layouts))
    config = json.loads((directory / "capture.json").read_bytes())["configuration"]
    return dict(
        burst=directory.name,
        source=source,
        mode=config["gain_mode"],
        manual_gain_db=(config["manual_gain_db"] if config["gain_mode"] == "manual" else None),
        sync_sha256=sha(sync_bytes),
        wrong_spacing=sync["wrong_spacing_pairs"],
        rows=rows,
    )


def summarize(records):
    events = [r for b in records for r in b["rows"]]
    summary = {}
    for length in LENGTHS:
        trials = [row for r in events for row in r["layouts"] if row["directory_bytes"] == length]
        eligible = [row for row in trials if row["marker"]["status"] != "out_of_band"]
        marker = [row["marker"] for row in eligible]
        supported = [row for row in eligible if row["layout_supported"]]
        fields = {a: [row["axes"][a] for row in trials if a in row["axes"]] for a in "XYZ"}
        summary[length] = dict(
            tested=len(trials),
            in_band_marker=len(eligible),
            marker_clean_held=sum(m["held_errors"] == 0 for m in marker),
            held_error_histogram=dict(Counter(m["held_errors"] for m in marker)),
            marker_modes=dict(Counter(m["mode"] for m in marker)),
            strongest_training=max((m["training_coherence"] for m in marker), default=None),
            strongest_hold_mean=max((m["held_projection"] for m in marker), default=None),
            strongest_marker_phase=max(
                (m["independent_bpsk_concentration"] for m in marker), default=None
            ),
            training_pass=sum(m["training_coherence"] >= 0.75 for m in marker),
            held_mean_pass=sum(m["held_projection"] >= 0.65 for m in marker),
            marker_phase_pass=sum(m["independent_bpsk_concentration"] >= 0.55 for m in marker),
            marker_raw_pass=sum(m["status"] == "marker_gate_passed" for m in marker),
            marker_control_pass={
                name: sum(
                    row["marker_controls"][name]["status"] == "marker_gate_passed" for row in trials
                )
                for name, _, _ in CONTROL_CELLS
            },
            supported=len(supported),
            axis_quality={a: sum(f["conditional_axis_quality"] for f in fields[a]) for a in "XYZ"},
            raw_candidate_bits={
                a: sum(f["read_bits"] for f in fields[a] if f["conditional_axis_quality"])
                for a in "XYZ"
            },
            reversed_axis_quality={
                a: sum(
                    f["read_bits"] >= MIN_AXIS_BITS
                    and f["wrong_symbol_phase_projection"] >= MIN_AXIS_PHASE
                    and f["wrong_symbol_phase_projection"] - f["phase_projection"]
                    >= MIN_SYMBOL_MARGIN
                    for f in fields[a]
                )
                for a in "XYZ"
            },
            max_axis_phase={
                a: max(
                    (f["phase_projection"] for f in fields[a] if f["phase_projection"] is not None),
                    default=None,
                )
                for a in "XYZ"
            },
            max_phase_invariant={
                a: max(
                    (f["phase_invariant_concentration"] for f in fields[a] if f["read_bits"]),
                    default=None,
                )
                for a in "XYZ"
            },
            visibility={
                k: dict(Counter(row["geometry_masks"][k] for row in trials))
                for k in ("id_low15", "X", "Y", "Z")
            },
            accepted_ids=[
                row["marker"]["id_low15"] for row in supported if "id_low15" in row["marker"]
            ],
            supported_axis_bits={
                a: sum(
                    row["axes"][a]["read_bits"]
                    for row in supported
                    if a in row["axes"] and row["axes"][a]["conditional_axis_quality"]
                )
                for a in "XYZ"
            },
        )
    freqs = [r["cfo_hz"] for r in events]
    return dict(
        bursts=len(records),
        starts=len(events),
        wrong_spacing=sum(b["wrong_spacing"] for b in records),
        starts_scored=sum(r["status"] == "scored" for r in events),
        cfo_range_hz=[min(freqs), max(freqs)] if freqs else None,
        layouts=summary,
    )


def run(root, output, decision_dir=None):
    if output.resolve().is_relative_to("/mnt/qnap01") or output.exists():
        raise ValueError("choose a new evidence directory outside QNAP")
    inputs = sorted((decision_dir or root / "id-analysis").glob("burst-*/wide_clock.json"))
    if not inputs:
        raise ValueError("no completed wide-clock results to score")
    output.mkdir(parents=True)
    records = []
    for p in inputs:
        r = burst(root / p.parent.name, p)
        records.append(r)
        (output / (r["burst"] + ".json")).write_text(
            json.dumps(r, separators=(",", ":"), allow_nan=False) + "\n"
        )
    out = dict(
        campaign=str(root.resolve()),
        field_probe_sha256=sha(Path(__file__).read_bytes()),
        usable_offsets_hz=MEASURED_EDGES,
        sample_rate_hz=SOURCE_RATE,
        profile_basis=(
            "Development radio .15 measured at 1342.343750 MHz and transferred to .20 marker IF."
        ),
        files={p.name: sha(p.read_bytes()) for p in sorted(output.glob("burst-*.json"))},
        aggregate=summarize(records),
        gain_splits={
            str(k): summarize([b for b in records if (b["mode"], b["manual_gain_db"]) == k])
            for k in sorted({(b["mode"], b["manual_gain_db"]) for b in records})
        },
    )
    (output / "summary.json").write_text(json.dumps(out, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("campaign", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--decision-dir", type=Path)
    args = p.parse_args()
    run(args.campaign, args.output, args.decision_dir)
