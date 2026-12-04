"""Carry individually measured native preambles through the periodic-clock gate."""

import numpy as np

from tools.rooftop_burst_replay import channel_reference, layout_evidence, sync
from tools.rooftop_burst_replay.field_soft import record_soft
from tools.rooftop_burst_replay.payload import fields, xyz

TIME_TOLERANCE_SAMPLES = 5
FREQUENCY_TOLERANCE_HZ = 60_000


def nearby(event, target):
    return (
        abs(event["sample_index"] - target["sample_index"]) <= TIME_TOLERANCE_SAMPLES
        and abs(event["cfo_hz"] - target["cfo_hz"]) <= FREQUENCY_TOLERANCE_HZ
    )


def link_expanded(ledger, candidates):
    """Describe observable time/frequency overlap without assigning a spacecraft identity."""
    unlinked = 0
    for event in ledger["events"]:
        if event["status"] != "supported_orphan":
            continue
        links = []
        for name, clock, track in candidates:
            for row in track["slots"]:
                r = row["target"]
                if r and r["accepted"] and nearby(event, r):
                    links.append(
                        dict(
                            branch=name,
                            clock=clock,
                            slot=row["slot"],
                            difference_samples=r["sample_index"] - event["sample_index"],
                            difference_hz=r["cfo_hz"] - event["cfo_hz"],
                        )
                    )
        event["expanded_matches"] = links
        unlinked += not links
    ledger.update(
        orphan_without_expanded_match=unlinked,
        match_tolerance_samples=TIME_TOLERANCE_SAMPLES,
        match_tolerance_hz=FREQUENCY_TOLERANCE_HZ,
    )


def _fields(reader, time, frequency, layout_rows=None, layout_offsets=()):
    lo, hi = channel_reference.FRACTIONAL_APERTURE
    if time + lo < 0 or time + hi >= len(reader.samples):
        return dict(status="capture_boundary")
    if reader.rails.searchsorted(int(np.floor(time + lo))) != reader.rails.searchsorted(
        int(np.ceil(time + hi)), side="right"
    ):
        return dict(status="adc_clipping")
    available = reader.arc.covered(fields.DATA, frequency)
    product = channel_reference.products(reader.samples, time, frequency, reader.arc)
    if layout_rows is not None:
        controls = []
        for offset in layout_offsets:
            pos = time + offset
            first = reader.rails.searchsorted(int(np.floor(pos + lo)))
            last = reader.rails.searchsorted(int(np.ceil(pos + hi)), side="right")
            if pos + lo < 0 or pos + hi >= len(reader.samples) or first != last:
                break
            controls.append(
                channel_reference.products(reader.samples, pos, frequency, reader.arc)[0]
            )
        result = layout_evidence.assess(np.stack((*product, *controls)), available)
        result["control_offsets_samples"] = [int(s) for s in layout_offsets[: len(controls)]]
        layout_rows[(time, frequency)] = result
    signed = record_soft(product[0], available)
    evidence = {}
    for key, values in signed.items():
        mask = np.isfinite(values)
        evidence[key] = dict(
            mask_lsb0=hex(sum(1 << int(i) for i in np.flatnonzero(mask))),
            hard_lsb0=hex(sum(1 << int(i) for i in np.flatnonzero(mask & (values < 0)))),
            score_lsb_first=[float(v) if np.isfinite(v) else None for v in values],
        )
    layouts = [
        dict(
            directory_bytes=v["directory_bytes"],
            marker=v["marker"],
            axes={
                axis: {
                    k: r[k] for k in ("raw_word", "mask", "read_bits", "conditional_axis_quality")
                }
                for axis, r in v["axes"].items()
            },
        )
        for v in fields.all_layouts(product, available)
        if v["layout_supported"]
    ]
    return dict(
        status="measured", directory_bytes=24, fields=evidence, marker_gated_records=layouts
    )


def analyze(iq, reader, tracks, direct, layout_rows=None):
    """Independently acquired controls and fixed-offset controls for unrepresented native pairs."""
    if direct is None:
        return dict(status="seeds_not_supplied", events=[], orphan_supported=0)
    controls = direct.get("wrong_lag", [])
    seeds = direct.get("target", [])
    represented = [
        (n, s["slot"], s["target"])
        for n, t in enumerate(tracks, 1)
        for s in t["slots"]
        if s["target"] and s["target"]["accepted"]
    ]

    def matching(event, rows):
        return [(clock, slot) for clock, slot, r in rows if nearby(event, r)]

    events = []
    seen = []
    references = None
    for seed in sorted(seeds, key=lambda r: (-sum(r["sync"]), r["sample_index"])):
        t, frequency = seed["sample_index"], seed["cfo_hz"]
        linked = matching(seed, represented)
        event = dict(sample_index=t, cfo_hz=frequency, sync=seed["sync"], strict_match=linked)
        if linked:
            event["status"] = "represented"
        elif matching(seed, seen):
            event["status"] = "duplicate_direct"
        else:
            if references is None:
                arc = reader.arc
                refs = sync.wide.sync_templates(
                    sync.wide.axis_model("X")[1], arc.center_bin, arc.width
                )
                references = [r / np.linalg.norm(r) for r in refs]
            tests = {
                name: sync.measure(iq, round(t * sync.UPSAMPLE), lag, references, frequency, offset)
                for name, (offset, lag) in sync.ARM_SPECS.items()
                if name != "target"
            }
            false_alias = any(
                abs(row["sample_index"] - t) <= 5 and abs(row["cfo_hz"] - frequency) <= 160_000
                for row in controls
            )
            valid = (
                all(r is not None and not r["accepted"] for r in tests.values()) and not false_alias
            )
            layout_offsets = ()
            if valid and layout_rows is not None:
                plan = xyz.soft.window_plan(
                    [t],
                    len(reader.samples),
                    channel_reference.RATE,
                    num_blocks=1,
                    aperture=channel_reference.FRACTIONAL_APERTURE,
                )
                if t in plan:
                    layout_offsets = plan[t][1]
            event.update(
                status="supported_orphan" if valid else "control_failed_or_incomplete",
                controls=tests,
                wrong_spacing_search_alias=false_alias,
                payload=_fields(reader, t, frequency, layout_rows, layout_offsets),
            )
            if valid:
                seen.append((0, 0, seed))
        events.append(event)
    events.sort(key=lambda r: r["sample_index"])
    return dict(
        status="measured",
        events=events,
        seeds=len(seeds),
        wrong_spacing_seeds=controls,
        represented=sum(r["status"] == "represented" for r in events),
        orphan_supported=len(seen),
    )
