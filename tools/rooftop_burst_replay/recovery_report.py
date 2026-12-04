"""Orchestrate the paired recovery study on one sealed burst; write additive artifacts."""

import json
from pathlib import Path

import numpy as np

from leo.contracts.rooftop_donor import target_word
from leo.operations.tle_archive import TleArchiveReader
from tools.rooftop_burst_replay import (
    allocation_header_report,
    donor_id,
    donor_orbit,
    fullsamp_identity,
    header_fragment_report,
    joint_id,
    layout_grammar_report,
    layout_id,
    layout_publication,
    layout_signature_report,
    minute_fields,
    modulation_report,
    motion_candidate,
    motion_weak,
    orbit_feasibility,
    recovery_fields,
    recovery_sync,
    shoulder_z,
    stable_prefix,
    velocity_prior,
    xy_motion,
)


def capture_envelope(burst, source, archive_root=Path("/var/lib/leo/tle")):
    if "causal_fleet_context" in source:
        return source["causal_fleet_context"]["envelope"]
    try:
        bracket = json.loads((burst / "host-utc-bracket.json").read_bytes())
    except FileNotFoundError:
        return dict(status="unavailable", reason="missing_capture_time_bracket")
    if bracket["source_capture_sha256"] != source["manifest_sha256"]:
        raise ValueError("orbital envelope time bracket belongs to another capture")
    return orbit_feasibility.fleet_envelope(
        bracket["before_arm_utc_ns"],
        bracket["after_acquisition_close_utc_ns"],
        TleArchiveReader(archive_root),
    )


def write(path, values):
    path.write_text(json.dumps(values, allow_nan=False, separators=(",", ":")) + "\n")


def clock_sources(tracks, blind):
    """Associate target ID reads by the acquisition ledger's matched clock or phase region."""
    originals = [(track, "strict", {}) for track in tracks]
    regions = {}
    for diag in [blind.get("target"), *blind.get("additional_target_searches", ())]:
        if not diag or not diag.get("passes"):
            continue
        region = diag["region"]
        reads = {f"folded/{region}": diag["id"]}
        regions[region] = reads
        matched = diag.get("matches_strict_clock")
        if matched is not None and not blind["wrong_spacing"]["passes"]:
            originals[matched - 1][2].update(reads)
    additional = [
        (
            track,
            "folded" if track["status"] == "corroborated" else "timing_only",
            regions[track["region"]],
        )
        for track in blind.get("candidates", ())
    ]
    return [*originals, *additional]


def pooled_identity(sources, *, timing_only):
    """Retain every gated partial, full and conflicting read for this physical clock."""
    evidence = {}
    conflict = False
    for source, decision in sources.items():
        conflict |= decision.get("status") == "conflicting_reads" or bool(
            decision.get("conflicting")
        )
        for name, row in (decision.get("reads") or {"summary": decision}).items():
            evidence[f"{source}/{name}"] = {k: row.get(k) for k in ("status", "low15", "low16")}
    pooled = minute_fields.reconcile_ids(evidence)
    if conflict:
        pooled = dict(status="conflicting_reads", low15=None, low16=None)
    elif timing_only and pooled["status"] != "conflicting_reads":
        pooled = dict(status="timing_only", low15=None, low16=None)
    return dict(**pooled, evidence=evidence)


def strict_donor_identity(original, pooled):
    if original.get("status") == "conflicting_reads" or pooled["status"] == "conflicting_reads":
        return dict(status="conflicting_reads", low15=None, low16=None)
    if original.get("status") == "accepted" and original.get("low16") == pooled["low16"]:
        return dict(status="accepted", low15=pooled["low15"], low16=pooled["low16"])
    return dict(
        status="low15_only" if pooled["low15"] is not None else "abstain",
        low15=pooled["low15"],
        low16=None,
    )


def donor_clock(reader, tracks, data, burst, source, channel, number, strict_id, pooled):
    evidence = donor_id.collect(
        reader,
        tracks,
        data,
        burst=burst.name,
        clock=number,
        channel=channel,
        manifest_sha256=source["manifest_sha256"],
        iq_sha256=source["iq_sha256"],
    )
    return dict(
        clock=number,
        origin="strict",
        identity=strict_donor_identity(strict_id, pooled),
        evidence=evidence,
    )


def donor_evidence(burst, source, channel, clocks):
    words = set()
    for clock in clocks:
        candidates = (clock["identity"]["low16"], target_word(clock["evidence"]))
        words.update(word for word in candidates if word is not None)
    return dict(
        schema="leo.rooftop-donor-evidence/v1",
        channel=channel,
        manifest_sha256=source["manifest_sha256"],
        clocks=clocks,
        orbit_by_word=donor_orbit.receipts(burst, source, words),
    )


def publish(staging, burst, source, iq, reader, tracks, originals, cp, narrow=None, direct=None):
    direct_layouts = {}
    timing, _ = recovery_sync.analyze(
        iq, source, tracks, reader, cp=cp, narrow=narrow, direct=direct, layout_rows=direct_layouts
    )
    write(staging / "recovery-sync.json", timing)
    map_ = recovery_fields.tuning(source["center_hz"])
    recovery_fields.render_tuning(staging / "recovery-spectrum.png", map_, timing["status"])
    clocks = clock_sources(tracks, timing["blind"])
    expanded_tracks = [
        recovery_sync.expanded_track(track, timing["tracks"][i]["revisions"])
        if origin == "strict"
        else recovery_sync.expanded_track(track)
        for i, (track, origin, _) in enumerate(clocks)
    ]
    clock_events = layout_publication.accepted_events(expanded_tracks)
    direct_rows = layout_publication.direct_rows(timing["direct"], direct_layouts)
    direct_events = [
        (row["sample_index"], row["cfo_hz"], "direct_seed", row["event_index"])
        for row in direct_rows
        if row["tier"] == "supported_orphan"
    ]
    for i, row in enumerate(direct_rows):
        # Expanded clock representations of this same supported seed are listed in
        # expanded_matches. Their shared target is not an independent collision.
        matches = row["expanded_matches"]
        same = (matches[0]["clock"], matches[0]["slot"]) if len(matches) == 1 else None
        others = [x for x in clock_events if (x[2], x[3]) != same]
        others.extend(x for x in direct_events if x[3] != i)
        direct_rows[i] = layout_publication.with_overlap(row, others)
    summary = dict(
        method=motion_candidate.METHOD,
        status=timing["status"],
        strict_clocks=len(tracks),
        layout_tuning=recovery_fields.layout_tuning(
            source["center_hz"], reader.arc if reader else None, tracks
        ),
        additional_clocks=sum(origin == "folded" for _, origin, _ in clocks),
        supported_unassigned_seeds=timing["direct"]["orphan_supported"],
        supported_seeds_outside_expanded_tracks=timing["direct"].get(
            "orphan_without_expanded_match", 0
        ),
        clocks=[],
        direct_layout_evidence=layout_publication.publish(
            staging / "direct-layout-evidence.json",
            source,
            map_["channel"],
            direct_rows,
            origin="direct_seeds",
        ),
    )
    envelope = None
    donor_clocks = []
    for n, (track, origin, id_sources) in enumerate(clocks, 1):
        original = origin == "strict"
        tentative = origin == "timing_only"
        if original:
            strict_data, baseline, original_id = originals[n - 1]
        expanded = expanded_tracks[n - 1]
        if original and all(
            bool(s["target"] and s["target"]["accepted"])
            == bool(e["target"] and e["target"]["accepted"])
            for s, e in zip(track["slots"], expanded["slots"], strict=True)
        ):
            expanded_data = strict_data
        else:
            expanded_data = minute_fields.read_track(reader, expanded, source["sample_rate_hz"])
        if not original and not tentative:
            strict_data = expanded_data
            legacy = xy_motion.analyze(burst.name, n, strict_data)
            baseline = velocity_prior.analyze(strict_data, legacy)
        if (
            envelope is None
            and not tentative
            and (
                expanded_data["eligible"].sum() >= xy_motion.MIN_FRAMES
                or (original and strict_data["eligible"].sum() >= xy_motion.MIN_FRAMES)
            )
        ):
            envelope = capture_envelope(burst, source)
        # Only original strict 60 MS/s ID-view observations enter the shoulder diagnostic.
        # tuning() above has already identified the actual marker frequency.
        shoulder_rows = [] if original and source["sample_rate_hz"] == 60_000_000 else None
        # The grammar uses one frame at a time. The cross-frame signature enforces
        # its own 24-frame minimum after exclusion of competing apertures.
        signature_rows = [] if shoulder_rows is not None else None
        observed = motion_candidate.read_observations(
            reader,
            expanded,
            expanded_data,
            True,
            shoulder_rows if original and strict_data is expanded_data else None,
            signature_rows if original and strict_data is expanded_data else None,
        )
        # The control offsets are part of the baseline observation. Expanding its
        # matched-window plan can move them. Preserve the original strict comparison.
        held_forecasts = {} if signature_rows is not None else None
        if tentative:
            candidate = dict(status="timing_only", axes={})
        else:
            strict_obs = (
                observed
                if strict_data is expanded_data
                else motion_candidate.read_observations(
                    reader, track, strict_data, False, shoulder_rows, signature_rows
                )
            )
            candidate = motion_candidate.analyze(
                reader,
                track,
                strict_data,
                baseline,
                observations=strict_obs,
                envelope=envelope,
                held_forecasts=held_forecasts,
            )
        strict_slots = np.flatnonzero(strict_data["active"]) if original else np.array([], int)
        weak = (
            motion_weak.weak_training(
                candidate,
                expanded_data,
                observed,
                strict_slots,
                burst=burst.name,
                number=n,
                envelope=envelope,
            )
            if original
            else dict(status="discovered_clock", axes={})
        )
        layers, covered = recovery_fields.target_matrix(reader, expanded, observed)
        strict_mask = strict_data["active"] if original else np.zeros(len(expanded["slots"]), bool)
        tiers = recovery_fields.timing_tiers(expanded, strict_mask)
        others = [event for event in clock_events if event[2] != n]
        others.extend(x for x in direct_events if not direct_rows[x[3]]["expanded_matches"])
        fragments = []
        later_header = (
            allocation_header_report.publish(
                staging,
                reader,
                track,
                strict_data,
                others,
                source,
                n,
                map_["channel"],
                fragment_rows=fragments,
            )
            if original and source["sample_rate_hz"] == 60_000_000
            else None
        )
        extra_header = (
            header_fragment_report.publish(
                staging, fragments, len(track["slots"]), source, n, map_["channel"], later_header
            )
            if later_header
            else None
        )
        shoulder = (
            shoulder_z.publish(
                staging,
                shoulder_rows,
                source,
                map_["channel"],
                n,
                len(track["slots"]),
                others,
                reader.arc,
            )
            if shoulder_rows
            else None
        )
        comparison_lengths = {}
        signature = (
            layout_signature_report.publish(
                staging,
                signature_rows,
                source,
                burst.name,
                map_["channel"],
                n,
                len(track["slots"]),
                others,
                reader.arc,
                held_forecasts=held_forecasts,
                comparison_lengths=comparison_lengths,
                trajectory_geometry=candidate.get("geometry_summary"),
            )
            if signature_rows
            else None
        )
        grammar = (
            layout_grammar_report.publish(
                staging,
                signature_rows,
                source,
                burst.name,
                map_["channel"],
                n,
                others,
                reader.arc,
                comparison_lengths if signature else None,
                held_forecasts=held_forecasts,
                fit=candidate,
            )
            if signature_rows
            else None
        )
        layout_rows = [
            layout_publication.with_overlap(r, others)
            for r in layout_publication.clock_rows(expanded, observed, tiers)
        ]
        layout_identity = (
            layout_id.publish(
                staging,
                signature_rows,
                source,
                burst,
                map_["channel"],
                n,
                others,
                orbit_reader=donor_orbit.receipts,
            )
            if signature_rows
            else None
        )
        extra_id = joint_id.publish(
            staging,
            signature_rows,
            source,
            burst,
            map_["channel"],
            n,
            others,
            layout_identity,
            orbit_reader=donor_orbit.receipts,
        )
        layout_summary = layout_publication.publish(
            staging / f"clock-{n:02d}-layout-evidence.json",
            source,
            map_["channel"],
            layout_rows,
            clock=n,
            origin=origin,
        )
        stem = f"clock-{n:02d}-recovery"
        mod, mod_rows = modulation_report.summarize(layout_rows, observed["modulation_results"])
        plot_name = f"clock-{n:02d}-parity-modulation.png"
        if modulation_report.render(staging / plot_name, mod_rows, source["sample_rate_hz"], n):
            mod["plot"] = plot_name
        recovery_fields.write_frames(
            staging / f"{stem}-frames.csv",
            expanded,
            strict_mask,
            layers,
            covered,
            observed["slot"],
            expanded_data["direct_records"],
        )
        recovery_fields.render(
            staging / f"{stem}-bits.png",
            layers,
            n,
            tiers,
        )
        if candidate["axes"]:
            recovery_fields.render_held(staging / f"{stem}-held.png", candidate)
        repeated = {
            field: recovery_fields.constant_bits(values, observed["slot"], burst.name, n)
            for field, values in observed["fields"].items()
            if field in ("id", "z")
        }
        totals = {
            k: dict(
                in_band=int(covered[k].sum()),
                measured=int(np.isfinite(v).sum()),
                matched_control_measured=int(np.isfinite(v[observed["slot"]]).sum()),
            )
            for k, v in layers.items()
        }
        count = sum(bool(s["target"] and s["target"]["accepted"]) for s in expanded["slots"])
        identity = None
        if not tentative:
            if original:
                id_sources["strict"] = original_id
            if original and count == len(strict_slots):
                identity = original_id
            else:
                if narrow is None:
                    from tools.rooftop_burst_replay.payload import wide

                    narrow = wide.virtual_receiver(
                        iq, source["center_hz"], wide.mr.RATE, wide.mr.SYNC_BW
                    )
                identity = minute_fields.number_decision(
                    narrow, expanded, burst=burst.name, track_number=n
                )
                id_sources["expanded"] = identity
        pooled = pooled_identity(id_sources, timing_only=tentative)
        if original:
            donor_clocks.append(
                donor_clock(
                    reader,
                    tracks,
                    strict_data,
                    burst,
                    source,
                    map_["channel"],
                    n,
                    original_id,
                    pooled,
                )
            )
        prefix_summary, prefix_details = {}, {}
        if original:
            p, detail = stable_prefix.assess(
                burst.name,
                n,
                observed,
                layout_rows,
                len(iq) / source["sample_rate_hz"],
                identified=strict_donor_identity(original_id, pooled)["status"] == "accepted",
            )
            prefix_summary["stable_prefix"] = p
            prefix_details["stable_prefix"] = {**p, **detail}
            combined, masks = stable_prefix.combine_motion(
                candidate, prefix_details["stable_prefix"]
            )
            if combined:
                plot = f"clock-{n:02d}-position-bit-sources.png"
                overview = dict(axes=combined)
                if stable_prefix.render_combined(
                    staging / plot,
                    masks,
                    len(expanded["slots"]),
                    n,
                    path_bits=candidate.get("curved_forecast", {}).get("bit_indices_lsb0", []),
                ):
                    overview["plot"] = plot
                prefix_summary["position_bit_sources"] = overview
                prefix_details["position_bit_sources"] = dict(
                    **overview, bit_order="lsb0", rows=masks
                )
        compact = dict(
            **prefix_summary,
            **({"layout_id": layout_identity} if layout_identity else {}),
            **extra_id,
            **({"allocation_header": later_header} if later_header else {}),
            **({"header_fragments": extra_header} if extra_header else {}),
            **({"shoulder_z": shoulder} if shoulder else {}),
            **({"layout_signature": signature} if signature else {}),
            **({"layout_grammar": grammar} if grammar else {}),
            **(
                {"curved_forecast": candidate["curved_forecast"]}
                if "curved_forecast" in candidate
                else {}
            ),
            clock=n,
            parity_modulation=mod,
            layout_evidence=layout_summary,
            origin=origin,
            nominal_slots=len(expanded["slots"]),
            strict_slots=len(strict_slots),
            candidate_slots=count - len(strict_slots),
            fields=totals,
            wider_strict_additions=timing["tracks"][n - 1]["wider_strict_additions"]
            if original
            else 0,
            pooled_id=pooled["low16"],
            conflicting_ids=pooled["status"] == "conflicting_reads",
            geometry=candidate.get("geometry_summary"),
            direct_records=len(expanded_data["direct_records"]),
            constant_bits={
                k: len(v["one_indices"]) + len(v["zero_indices"]) for k, v in repeated.items()
            },
            axes={
                axis: {
                    **{
                        k: v[k]["supported_count"]
                        for k in (
                            "baseline",
                            "common",
                            "weighted",
                            "finer_common",
                            "curved_common",
                            "curved_both",
                        )
                    },
                    "finer_24_28": sum(
                        24 <= b <= 28 for b in v["finer_common"]["supported_indices"]
                    ),
                    "common_24_28": sum(24 <= b <= 28 for b in v["common"]["supported_indices"]),
                    "both_20_23": sum(20 <= b <= 23 for b in v["curved_both"]["supported_indices"]),
                    "both_24_28": sum(24 <= b <= 28 for b in v["curved_both"]["supported_indices"]),
                    "curved_24_28": sum(
                        24 <= b <= 28 for b in v["curved_common"]["supported_indices"]
                    ),
                    "finer_20_23": sum(
                        20 <= b <= 23 for b in v["finer_common"]["supported_indices"]
                    ),
                    "curved_20_23": sum(
                        20 <= b <= 23 for b in v["curved_common"]["supported_indices"]
                    ),
                }
                for axis, v in candidate["axes"].items()
            },
        )
        if original:
            compact["fullsamp"] = dict(
                identity=fullsamp_identity.decision_for_worker(
                    original_id,
                    layout_identity,
                    extra_id.get("joint_id"),
                    rows=signature_rows or [],
                    strict_competitors=fullsamp_identity.strict_competitors(tracks, n),
                    diagnostic_competitors=others,
                    burst=burst,
                    number=n,
                    staging=staging,
                    source=source,
                    channel=map_["channel"],
                ),
                motion=motion_candidate.primary_summary(candidate),
            )
        write(
            staging / f"{stem}.json",
            dict(
                schema="leo.rooftop-bit-recovery-clock/v1",
                manifest_sha256=source["manifest_sha256"],
                **(compact | prefix_details),
                parity_modulation_rows=mod_rows,
                strict_motion=candidate,
                weak_motion=weak,
                constant_signs=repeated,
                directory_bytes=map_["directory_bytes"],
                pooled_id_ledger=pooled,
                expanded_id_read=identity,
                marker_gated_records=expanded_data["direct_records"],
                frames_csv=f"{stem}-frames.csv",
                bits_png=f"{stem}-bits.png",
            ),
        )
        summary["clocks"].append(compact)
    write(
        staging / "donor-evidence.json",
        donor_evidence(burst, source, map_["channel"], donor_clocks),
    )
    write(
        staging / "recovery.json",
        dict(
            schema="leo.rooftop-bit-recovery/v1",
            manifest_sha256=source["manifest_sha256"],
            **summary,
            tuning=map_,
            fleet_envelope=envelope,
            timing="recovery-sync.json",
            score="Signed bounded phase evidence; positive favors zero.",
            controls=list(motion_candidate.ARMS),
            random_whole_frame_seeds=list(xy_motion.SEEDS),
        ),
    )
    return summary
