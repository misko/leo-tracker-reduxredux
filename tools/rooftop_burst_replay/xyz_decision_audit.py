"""Publish the per-clock decision trail alongside the nominal FULLSAMP05 decoder."""

from collections import Counter

from matplotlib.figure import Figure

from . import minute_quality, recovery_report
from .offset_witness import PLACEMENTS

SCHEMA = "leo.rooftop-xyz-decision-audit/v1"
STAGES = (
    "opportunities",
    "accepted_frames",
    "eligible_frames",
    "scored_frames",
    "supported_frames",
    "fill_frames",
)
COUNTS = (
    "baseline",
    "added",
    "shadow_added",
    "conflicts",
    "shadow_conflicts",
    "new_clock_sites",
    "added_repeated_folds_sites",
)


def clock(number, source, track, axes, witness, address, measurements, payload):
    slots = []
    for i, row in enumerate(track["slots"]):
        target = row.get("target")
        sample = target["sample_index"] if target else row["predicted_sample"]
        slots.append(
            dict(
                slot=i,
                timing_fold=row["fold"],
                accepted=bool(target and target["accepted"]),
                measured=bool(target),
                predicted_sample=row["predicted_sample"],
                counter8=None
                if sample is None
                else 8 * int(source["first_sample_sequence"]) + round(8 * sample),
                received_cfo_hz=target["cfo_hz"] if target else None,
                pss_sss=target["sync"] if target else None,
                timing_residual_eighths=(
                    round(8 * (sample - row["predicted_sample"]))
                    if target and row["predicted_sample"] is not None
                    else None
                ),
                **minute_quality.slot_quality(row),
            )
        )
    groups = {}
    for item in witness["witnesses"]:
        groups.setdefault(item["directory_bytes"], set()).add(item["slot"])
    supported = {slot for group in groups.values() for slot in group}
    filled = set(payload["fill_slots"])
    if not filled <= supported:
        raise ValueError("Alternate fill without held address evidence on this frame")
    placement_blanks = {name: dict.fromkeys("XYZ", 0) for name in PLACEMENTS}
    partial_x = dict.fromkeys(PLACEMENTS, 0)
    for frame in payload["frames"]:
        if frame["slot"] in payload["conflicting_address_slots"]:
            continue
        for candidate in frame["candidates"]:
            for axis, evidence in candidate["axes"].items():
                controls = evidence["alternate_by_placement"]
                for name, read in zip(PLACEMENTS, controls, strict=True):
                    placement_blanks[name][axis] += int(read["blank_on_held_bank"], 16).bit_count()
                if axis == "X" and "shadow_by_placement" in evidence:
                    for name, read in zip(PLACEMENTS, evidence["shadow_by_placement"], strict=True):
                        partial_x[name] += int(read["extra_blank_on_held_bank"], 16).bit_count()
    counts = {}
    for axis in "XYZ":
        native = payload["counts"][axis]
        counts[axis] = {k: native[k] for k in COUNTS}
        counts[axis]["baseline"] = sum(axes[axis]["counts_by_bit"]["promoted"])
    summary = dict(
        opportunities=len(slots),
        accepted_frames=sum(s["accepted"] for s in slots),
        eligible_frames=len(address["frames"]),
        scored_frames=witness["scored_frames"],
        supported_frames=len(supported),
        fill_frames=len(filled),
        axes=counts,
        conflicting_address_frames=len(payload["conflicting_address_slots"]),
        placement_blank_readings=placement_blanks,
        partial_x_increment_by_placement=partial_x,
        bank_decisions=dict(
            Counter(bank["reason"] for f in address["frames"] for bank in f["banks"])
        ),
        directories=[
            dict(directory_bytes=d, frames=len(group), axes=payload["by_directory"][str(d)])
            for d, group in sorted(groups.items())
        ],
    )
    return dict(
        clock=number,
        summary=summary,
        opportunities=slots,
        address=address,
        measurements=measurements,
        payload=payload,
    )


def publish(output, recording, clocks):
    totals = {k: sum(c["summary"][k] for c in clocks) for k in STAGES}
    axes = {
        axis: {key: sum(c["summary"]["axes"][axis][key] for c in clocks) for key in COUNTS}
        for axis in "XYZ"
    }
    groups = Counter()
    directory_counts = {}
    bank_decisions = Counter()
    details = []
    for c in clocks:
        bank_decisions.update(c["summary"]["bank_decisions"])
        for d in c["summary"]["directories"]:
            size = d["directory_bytes"]
            groups[size] += d["frames"]
            by_axis = directory_counts.setdefault(size, {axis: Counter() for axis in "XYZ"})
            for axis in "XYZ":
                by_axis[axis].update(d["axes"][axis])
        file = f"clock-{c['clock']:02d}-xyz-decision-audit.json"
        recovery_report.write(
            output / file,
            dict(
                schema="leo.rooftop-xyz-decision-clock/v1",
                recording=recording,
                **c,
            ),
        )
        details.append(dict(clock=c["clock"], artifact=file, summary=c["summary"]))
    summary = dict(
        **totals,
        clocks=len(clocks),
        axes=axes,
        placement_blank_readings={
            p: {
                a: sum(c["summary"]["placement_blank_readings"][p][a] for c in clocks)
                for a in "XYZ"
            }
            for p in PLACEMENTS
        },
        partial_x_increment_by_placement={
            p: sum(c["summary"]["partial_x_increment_by_placement"][p] for c in clocks)
            for p in PLACEMENTS
        },
        directories=[
            dict(directory_bytes=d, frames=n, axes=directory_counts[d])
            for d, n in sorted(groups.items())
        ],
        bank_decisions=dict(bank_decisions),
        conflicting_address_frames=sum(c["summary"]["conflicting_address_frames"] for c in clocks),
        status="no_clock"
        if not clocks
        else "evaluated"
        if totals["supported_frames"]
        else "no_supported_alternate",
    )
    recovery_report.write(
        output / "xyz-decision-audit.json",
        dict(
            schema=SCHEMA,
            recording=recording,
            algorithm_name="FULLSAMP05",
            nominal_directory_bytes=24,
            significance="One reading is one conditionally corroborated bit on one frame.",
            denominators="Each slot is counted within its acquired clock.",
            fold_basis="Timing, motion, expansion and receiver-millisecond folds are separate.",
            source_artifact="fullsamp05.json",
            synchronization_artifact="synchronization.json",
            summary=summary,
            clocks=details,
        ),
    )
    render(output / "xyz-decision-audit.png", recording, summary)


def render(path, recording, summary):
    fig = Figure(figsize=(9.2, 5.6), layout="constrained")
    left, right = fig.subplots(1, 2, gridspec_kw={"width_ratios": [1.2, 1]})
    fig.suptitle(f"Alternate XYZ addresses · {recording}", weight="bold")
    values = [summary[k] for k in STAGES]
    bars = left.barh(range(len(values)), values, color="#196962")
    left.set_yticks(
        range(len(values)),
        [
            "Clock slots",
            "Frame starts",
            "Payload apertures",
            "Address tested",
            "Address witnessed",
            "X/Y fill",
        ],
    )
    left.invert_yaxis()
    left.set_xlim(0, max(1, max(values) * 1.25))
    left.bar_label(bars, padding=4)
    left.set(xlabel="Clock-frame observations", title="Frames through each check")
    counts = summary["axes"]
    for j, (k, name, color) in enumerate(
        [
            ("added", "Witnessed fills", "#196962"),
            ("shadow_added", "Additional with partial aperture", "#bf7137"),
        ]
    ):
        additions = [counts[a][k] - (counts[a]["added"] if j else 0) for a in "XYZ"]
        bars = right.bar(
            [i + 0.36 * j for i in range(3)], additions, width=0.34, color=color, label=name
        )
        right.bar_label(bars, padding=3)
    right.set_xticks([i + 0.18 for i in range(3)], ["X", "Y", "Z"])
    right.set_ylim(0, max(1, max(c["shadow_added"] for c in counts.values()) * 1.2))
    right.set(title="Previously blank frame-bits", ylabel="Conditional additions")
    right.legend(loc="upper center", bbox_to_anchor=(0.5, -0.09), frameon=False, fontsize=8)
    if not summary["clocks"]:
        left.set_title("No frame clock acquired")
        right.set_title("No frames available for evaluation")
    fig.savefig(path, dpi=125)
