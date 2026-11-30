"""Apply the frozen ID and coordinate readers to alternative preamble-only Doppler fits."""

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parent / "2026_11_29_rooftop_manual_id"
sys.path.insert(0, str(PRIOR))
import id_linked_stack as xyz  # noqa: E402
import record_fields as fields  # noqa: E402
import wide_clock as wide  # noqa: E402


def native_rows(rows):
    rows = sorted(rows, key=lambda r: r["sample_index"])
    samples = [r["sample_index"] for r in rows]
    if len(set(samples)) != len(samples) or any(not float(8 * t).is_integer() for t in samples):
        raise ValueError("each frame needs one distinct start on the eighth-sample grid")
    return [{key: r[key] for key in ("sample_index", "cfo_hz", "sync")} for r in rows]


def matching_slots(rows, anchor, period):
    ticks = np.rint([(r["sample_index"] - anchor) / period for r in rows]).astype(int)
    if len(set(ticks)) != len(rows) or any(
        abs(r["sample_index"] - (anchor + k * period)) > 32
        for r, k in zip(rows, ticks, strict=True)
    ):
        raise ValueError("frame set no longer on the documented 750 Hz clock")
    return ticks


def split_sets(rows, original, anchor, period):
    ticks = matching_slots(rows, anchor, period)
    old = set(matching_slots(original, anchor, period))
    intersection = [r for r, k in zip(rows, ticks, strict=True) if k in old]
    added = [r for r, k in zip(rows, ticks, strict=True) if k not in old]
    result = {"all": rows}
    if added and intersection:
        result.update(overlap=intersection, newly_admitted=added)
    return result


def read_events(mode, document, archived):
    if document["source"] != archived:
        raise ValueError("revised preambles and verified IQ are from different sources")
    if mode.startswith(("individual_", "fractional_")):
        target = mode.split("_", 1)[1]
        rows = [s["target"][target] for s in document["slots"]]
        return native_rows(r for r in rows if r["accepted"])
    model, gate = mode.rsplit("_", 1)
    return native_rows(r for r in document["rows_by_model"][model] if r[gate])


def one_set(rows, source, narrow, directory, family, field_dir, fractional=None):
    times = np.array([r["sample_index"] for r in rows])
    offsets = np.array([r["cfo_hz"] for r in rows])
    id_result = wide.evaluate(narrow, times, offsets, 0, len(narrow))
    decision = {k: v for k, v in id_result.items() if k != "control_and_target_fits"}
    if len(rows) < 1:
        return dict(detections=0, full_id=decision)
    # Reuse both prior evaluators unchanged through their native frozen-preamble input.
    field_dir.mkdir(parents=True)
    frozen = field_dir / "sync.json"
    frozen.write_text(
        json.dumps(
            dict(source=source, sync_rows=rows, sync_pairs=len(rows), wrong_spacing_pairs=None)
        )
    )
    if fractional is None:
        frame_record = fields.burst(directory, frozen)
        layouts = [a for event in frame_record["rows"] for a in event["layouts"]]
    else:
        layouts = fractional.layouts(rows)
    layout24 = [a for a in layouts if a["directory_bytes"] == 24]
    single = dict(
        marker_passes=sum(r["layout_supported"] for r in layouts),
        axis_passes={
            a: sum(r["axes"].get(a, {}).get("conditional_axis_quality", False) for r in layouts)
            for a in "XYZ"
        },
        best_layout24_axis_phase={
            a: max(r["axes"][a]["phase_projection"] for r in layout24) for a in "XYZ"
        },
    )
    result = dict(detections=len(rows), full_id=decision, single_frame=single)
    if fractional is None:
        stacked = xyz.track_evidence(
            directory.parent, frozen, {"native_samples": times.tolist(), "full": id_result}, family
        )
    else:
        stacked = fractional.stack(rows, family)
    out = {
        k: stacked[k]
        for k in (
            "used_epochs",
            "excluded_clipped",
            "block_counts",
            "tested_by_axis",
            "passed",
            "high_prefix_bits",
            "decisions",
        )
    }
    out["strongest_by_axis"] = {
        a: max(
            (r for r in out["decisions"] if r["axis"] == a), key=lambda r: r["margin"], default=None
        )
        for a in "XYZ"
    }
    result["id_linked_stack" if id_result["low15"] is not None else "unattributed_stack"] = out
    return result


def run(inputs):
    prior_file = PRIOR / "fields-id-linked-stack.json"
    (prior,) = json.loads(prior_file.read_bytes())
    directory = Path(prior["source"]["path"])
    pairs, source = fields.read_science(directory)
    original_path = directory.parent / "id-analysis" / directory.name / "wide_clock.json"
    raw = original_path.read_bytes()
    old = json.loads(raw)
    if (
        prior["source"] != source
        or old["source"] != source
        or fields.sha(raw) != prior["sync_sha256"]
    ):
        raise ValueError("archived ID-accepted track and science refills disagree")
    (track,) = old["measured_clock_tracks"]
    raw_iq = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    narrow = wide.virtual_receiver(raw_iq, source["center_hz"], wide.mr.RATE, wide.mr.SYNC_BW)
    fractional = None
    if any(name.startswith("fractional_") for name, _ in inputs):
        from payload_fractional import FractionalFields

        fractional = FractionalFields(raw_iq, pairs, source, directory)
    del pairs, raw_iq
    starts = set(track["native_samples"])
    baseline = native_rows(r for r in old["sync_rows"] if r["sample_index"] in starts)
    source_files = dict(original=prior["sync_sha256"])
    groups = dict(baseline={"all": baseline})
    for mode, path in inputs:
        contents = path.read_bytes()
        events = read_events(mode, json.loads(contents), source)
        source_files[mode] = hashlib.sha256(contents).hexdigest()
        groups[mode] = split_sets(events, baseline, min(starts), track["clock"]["period_samples"])
    outputs = {}
    with tempfile.TemporaryDirectory() as temp:
        for name, sets in groups.items():
            outputs[name] = {}
            for label, rows in sets.items():
                parent = Path(temp) / name / label / directory.name
                outputs[name][label] = one_set(
                    rows,
                    source,
                    narrow,
                    directory,
                    prior["family"],
                    parent,
                    fractional if name.startswith("fractional_") else None,
                )
    original = outputs["baseline"]["all"]
    if (
        original["full_id"]["decision"] != track["full"]["decision"]
        or original["full_id"]["low16"] != prior["low16"]
        or original["id_linked_stack"]["passed"] != prior["passed"]
    ):
        raise ValueError("identity or coordinate acceptance differs from original replay")
    measured = original["id_linked_stack"]["decisions"]
    np.testing.assert_allclose(
        [r["margin"] for r in measured],
        [r["margin"] for r in prior["decisions"]],
        atol=1e-12,
        rtol=0,
    )
    return dict(
        source=source,
        sync_sha256=source_files,
        campaign_correction=prior["family"],
        results=outputs,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--input", action="append", nargs=2, metavar=("MODEL_GATE", "PATH"), default=[])
    args = p.parse_args()
    doc = run([(name, Path(path)) for name, path in args.input])
    with args.output.open("x") as out:
        json.dump(doc, out, indent=2, allow_nan=False)
        out.write("\n")
