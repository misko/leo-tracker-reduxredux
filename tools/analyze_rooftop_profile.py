"""Run the published FULLSAMP receiver for each verified continuous rooftop profile."""

import argparse
import json
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from tools.analyze_minute_burst import digest, write  # noqa: E402
from tools.rooftop_burst_replay import (  # noqa: E402
    fs05_diagnostics,
    fullsamp03,
    fullsamp04,
    fullsamp04_plots,
    fullsamp05,
    fullsamp_comparison,
    fullsamp_identity,
    fullsamp_publication,
    ground_track_report,
    joint_id,
    layout_id,
    los_publication,
    minute_fields,
    minute_quality,
    motion_candidate,
    profile_comparison,
    profile_coordinates,
    profile_diagnostics,
    profile_source,
    recovery_report,
    second_motion_order,
    second_orbit,
    second_signal,
    sync,
    velocity_prior,
    xy_motion,
    xyz_decision_audit,
)
from tools.rooftop_burst_replay.payload import FractionalFields, wide  # noqa: E402

SCHEMA = "leo.rooftop-profile-comparison/v2"
PREVIOUS_SCHEMA = "leo.rooftop-profile-comparison/v1"
SECOND_SCHEMA = "leo.rooftop-second-fullsamp/v3"
FS06_SECOND_SCHEMA = "leo.rooftop-second-fullsamp/v4"
FS07_SECOND_SCHEMA = "leo.rooftop-second-fullsamp/v5"
FS04_SECOND_SCHEMA = "leo.rooftop-second-fullsamp/v2"
PREVIOUS_SECOND_SCHEMA = "leo.rooftop-second-fullsamp/v1"


def id_decision(out, burst, source, number, tracks, narrow, rows):
    if narrow is None:
        return dict(
            status="nominal_id_out_of_band_alternate_layouts_unevaluated",
            conflict=False,
            **fullsamp_identity.mask_word(0, 0),
        )
    original = minute_fields.number_decision(
        narrow, tracks[number - 1], burst=burst.name, track_number=number
    )
    write(out / f"clock-{number:02d}-id.json", original)
    others = fullsamp_identity.strict_competitors(tracks, number)
    args = out, rows, source, burst, source["channel"], number, others
    options = dict(orbit_reader=lambda *_: {}, strict_primary=True)
    layout = layout_id.publish(*args, **options)
    addition = joint_id.publish(*args, layout, **options)
    return fullsamp_identity.decision_for_worker(
        original,
        layout,
        addition.get("joint_id"),
        rows=rows,
        strict_competitors=others,
        diagnostic_competitors=others,
        burst=burst,
        number=number,
        staging=out,
        source=source,
        channel=source["channel"],
    )


def direct_words(output, stem, data):
    """Count complete single-frame field reads only after their own marker and phase gates."""
    records = data["direct_records"]
    complete = {axis: set() for axis in "XYZ"}
    same_frame = set()
    for record in records:
        passed = {
            axis
            for axis, measure in record["axes"].items()
            if measure["read_bits"] == 64 and measure["conditional_axis_quality"]
        }
        for axis in passed:
            complete[axis].add(record["slot"])
        if len(passed) == 3:
            same_frame.add(record["slot"])
    artifact = f"{stem}-direct-records.json"
    recovery_report.write(
        output / artifact,
        dict(marker_qualified_layout_rows=records, nominal_d24_complete_x=data["words"]),
    )
    return dict(
        marker_qualified_layout_rows=len(records),
        complete_axis_frames={k: len(v) for k, v in complete.items()},
        same_frame_complete_xyz_slots=sorted(same_frame),
        artifact=artifact,
    )


def status_for(clocks):
    if not clocks:
        return "no_clock"
    for c in clocks:
        if (
            c["identity"]["id_bits"]
            or c["z"]["constant_sign_candidates"]
            or any(a["added"] for a in c.get("upper_sign_estimates", {}).values())
            or any(c["direct"]["complete_axis_frames"].values())
            or any(a["supported_bits"] or a["quality_passes"] for a in c["motion"]["axes"].values())
        ):
            return "measured"
    return "insufficient_data"


def promote_second_clock(
    burst,
    output,
    iq,
    reader,
    track,
    source,
    data,
    observations,
    before,
    ledger,
    result,
    *,
    observation_sink=None,
    fusion_clocks=None,
    shadow06=None,
    default06=False,
    selected07=None,
    offset_clocks=None,
    decision_clocks=None,
    pregate=None,
    z_metrics=None,
):
    """Add paired timing and payload evidence to a completed FULLSAMP03 clock."""
    number, primary, z = before["clock"], before["motion"], before["z"]
    stem = f"clock-{number:02d}"
    expanded, audit, added = fullsamp04.acquire(iq, source, track)
    if added.any():
        data = minute_fields.read_track(reader, expanded, source["sample_rate_hz"])
        previous_z = observations["slot"]
        observations = motion_candidate.read_observations(
            reader, expanded, data, collect_fullsamp03=True, collect_fullsamp04=True
        )
        stable = fullsamp04.z_folds(
            burst.name, number, previous_z, observations["slot"], len(added)
        )
        if pregate is not None:
            pregate.update(z_folds=stable, z_slot=observations["slot"])
        z_metrics = profile_coordinates.measure(
            reader, expanded, data, observations, source, number, fold_labels=stable
        )
        z = dict(
            z,
            matched_clean_frames=z_metrics["matched_clean_frames"],
            constant_sign_candidates=z_metrics["constant_sign_candidates"]["supported_count"],
            artifact=f"{stem}-fullsamp04-z.json",
        )
        recovery_report.write(output / z["artifact"], z_metrics)
    track04, ledger04, audit["axes"], direct_signs = fullsamp04.extend(
        primary,
        ledger,
        result,
        observations,
        added,
        burst.name,
        number,
        midpoint_s=source["duration_s"] / 2,
        pregate=pregate,
    )
    audit["clock"] = number
    audit["direct_signs_artifact"] = f"{stem}-direct-signs.json"
    audit["conditional_z_signs"] = z["constant_sign_candidates"]
    audit["baseline_conditional_z_signs"] = before["z"]["constant_sign_candidates"]
    direct_signs.update(
        clock=number,
        recording=burst.name,
        actual_if_hz=source["center_hz"],
        channel=source["channel"],
        tuning=source["tuning"],
        guarded_aperture_basis="per-slot held carrier correction at the verified IF",
        conditional_only=True,
    )
    recovery_report.write(output / audit["direct_signs_artifact"], direct_signs)
    motion04 = f"{stem}-fullsamp04-motion.json"
    recovery_report.write(output / motion04, ledger04)
    if observation_sink is not None:
        observation_sink(number, observations, expanded, ledger04, source)
    if fusion_clocks is not None:
        fusion_clocks.append(
            fullsamp05.analyze(
                burst.name,
                number,
                observations,
                expanded,
                ledger04,
                z_metrics,
                source,
                offset_clocks=offset_clocks,
                decision_clocks=decision_clocks,
                pregate=pregate,
                reader=reader,
                shadow06=shadow06,
                default06=default06,
                selected07=selected07,
            )
        )
    starts = [
        s["target"]["sample_index"]
        for s in expanded["slots"]
        if s["target"] and s["target"]["accepted"]
    ]
    counters = [8 * source["first_sample_sequence"] + round(8 * s) for s in starts]
    mid8 = 4 * (source["capture_first_sample_sequence"] + source["capture_end_sample_sequence"])
    clock04 = dict(
        before,
        accepted_frames=len(starts),
        accepted_after_capture_midpoint=sum(x >= mid8 for x in counters),
        accepted_eighth_sample_counters=counters,
        baseline03_motion=primary,
        baseline03_motion_artifact=before["motion_artifact"],
        baseline03_accepted_frames=before["accepted_frames"],
        baseline03_z=before["z"],
        z=z,
        motion=track04,
        motion_artifact=motion04,
        direct=direct_words(output, stem + "-fullsamp04", data),
    )
    j, c = fullsamp04.fields(observations)
    i = np.searchsorted(observations["slot"], ledger04["slot"])
    reference = dict(
        slot=ledger04["slot"],
        folds=ledger04["folds"],
        time_s=ledger04["time_s"],
        axes={
            axis: dict(primary_target_soft=j[i, 0, a], primary_common_soft=c[i, 0, a])
            for a, axis in enumerate("XY")
        },
    )
    return clock04, expanded, reference, audit


def analyze_view(
    burst,
    output,
    samples,
    source,
    stats,
    *,
    block_cache=None,
    promoted=None,
    second_diagnostics=False,
    replay_fullsamp04=False,
    observation_sink=None,
    release05=False,
    shadow06=None,
    default06=False,
    selected07=None,
):
    if promoted is None:
        promoted = source["view"] == "full"
    iq = np.empty(len(samples), dtype="complex64")
    iq.real = samples[:, 0]
    iq.imag = samples[:, 1]
    if release05 and not (promoted and second_diagnostics and source["duration_s"] == 1.0):
        raise ValueError("FULLSAMP05 requires the full verified one-second science interval")
    direct = {} if release05 else None
    measured = sync.recover(iq, source, diagnostics=True, block_cache=block_cache, direct=direct)
    tracks = measured["tracks"]
    if replay_fullsamp04 and (not promoted or source["duration_s"] != 0.2):
        raise ValueError("offline FULLSAMP04 short replay requires a promoted 200 ms view")
    promoted_second = replay_fullsamp04 or bool(
        promoted and second_diagnostics and source["duration_s"] == 1.0
    )
    evidence04 = dict(
        schema="leo.rooftop-fullsamp04/v1",
        algorithm_name=fullsamp04.ALGORITHM,
        baseline_algorithm=fullsamp03.ALGORITHM,
        recording=burst.name,
        source=source,
        calibration_sha256=fullsamp04.CALIBRATION_SHA256,
        clocks=[],
    )
    phase_reference = {}
    fusion_clocks = [] if release05 else None
    offset_clocks = [] if release05 else None
    decision_clocks = [] if release05 else None
    id_view = source["tuning"] == "id"
    if tracks:
        reader = FractionalFields(iq, samples, source, burst, receipt=stats)
        narrow = (
            wide.virtual_receiver(iq, source["center_hz"], wide.mr.RATE, wide.mr.SYNC_BW)
            if id_view
            else None
        )
    clocks = []
    envelope = None
    for number, track in enumerate(tracks, 1):
        data = minute_fields.read_track(reader, track, source["sample_rate_hz"])
        legacy = xy_motion.analyze(burst.name, number, data, duration_s=source["duration_s"])
        baseline = velocity_prior.analyze(data, legacy)
        signature = [] if id_view else None
        observations = motion_candidate.read_observations(
            reader,
            track,
            data,
            signature_rows=signature,
            collect_fullsamp03=promoted,
            collect_fullsamp04=promoted_second,
        )
        if baseline["status"] == "analyzed" and envelope is None:
            envelope = dict(
                recovery_report.capture_envelope(burst, source),
                half_window_s=source["duration_s"] / 2,
            )
        local_velocities = {} if promoted else None
        result = motion_candidate.analyze(
            reader,
            track,
            data,
            baseline,
            observations=observations,
            envelope=envelope,
            local_velocities=local_velocities,
        )
        stem = f"clock-{number:02d}"
        recovery_report.write(output / f"{stem}-motion.json", result)
        metrics = profile_coordinates.measure(reader, track, data, observations, source, number)
        recovery_report.write(output / f"{stem}-z.json", metrics)
        z = dict(
            status="conditional_d24_signs",
            matched_clean_frames=metrics["matched_clean_frames"],
            constant_sign_candidates=metrics["constant_sign_candidates"]["supported_count"],
            artifact=f"{stem}-z.json",
        )
        starts = [
            s["target"]["sample_index"]
            for s in track["slots"]
            if s["target"] and s["target"]["accepted"]
        ]
        clocks.append(
            dict(
                clock=number,
                opportunities=len(track["slots"]),
                accepted_frames=len(starts),
                accepted_after_capture_midpoint=sum(
                    source["first_sample_sequence"] + s
                    >= (
                        source["capture_first_sample_sequence"]
                        + source["capture_end_sample_sequence"]
                    )
                    // 2
                    for s in starts
                ),
                accepted_eighth_sample_counters=[
                    source["first_sample_sequence"] * 8 + round(s * 8) for s in starts
                ],
                identity=id_decision(output, burst, source, number, tracks, narrow, signature),
                direct=direct_words(output, stem, data),
                modeled_passband=dict(
                    offsets_hz=list(reader.arc.bounds),
                    calibration_if_hz=(
                        None
                        if reader.arc.provenance == "nominal_width_only"
                        else profile_source.profile.CENTERS["xyz"]
                    ),
                    scope=(
                        "nominal_rf_bandwidth_only_uncalibrated"
                        if reader.arc.provenance == "nominal_width_only"
                        else "transferred_to_id_if"
                        if id_view
                        else "transferred_to_xyz_direct_if"
                        if source["tuning"] == "xyz_direct"
                        else "matched_reference_at_xyz_if"
                    ),
                ),
                motion=motion_candidate.primary_summary(result),
                motion_artifact=f"{stem}-motion.json",
                z=z,
            )
        )
        if promoted:
            original = clocks[-1]
            pregate = {} if release05 else None
            if pregate is not None:
                z_slot = observations["slot"]
                pregate.update(
                    z_slot=z_slot,
                    z_folds=np.array(
                        [
                            xy_motion.frame_folds(burst.name, number, z_slot, seed)
                            for seed in xy_motion.SEEDS
                        ]
                    ),
                )
            primary, ledger = fullsamp03.analyze(
                result,
                original["motion"],
                data,
                observations,
                local_velocities,
                source["channel"],
                pregate=pregate,
            )
            artifact = f"{stem}-fullsamp03-motion.json"
            recovery_report.write(output / artifact, ledger)
            clocks[-1] = dict(
                original,
                motion=primary,
                motion_artifact=artifact,
                reference_motion=original["motion"],
                reference_motion_artifact=original["motion_artifact"],
            )
            if promoted_second:
                clock04, track04, reference, audit = promote_second_clock(
                    burst,
                    output,
                    iq,
                    reader,
                    track,
                    source,
                    data,
                    observations,
                    clocks[-1],
                    ledger,
                    result,
                    observation_sink=observation_sink,
                    fusion_clocks=fusion_clocks,
                    shadow06=shadow06,
                    default06=default06,
                    selected07=selected07,
                    offset_clocks=offset_clocks,
                    decision_clocks=decision_clocks,
                    pregate=pregate,
                    z_metrics=metrics,
                )
                clocks[-1] = clock04
                if release05:
                    clock04["upper_sign_estimates"] = {
                        axis: {
                            key: sum(evidence["counts_by_bit"][key])
                            for key in ("baseline", "promoted", "added", "strict_added")
                        }
                        for axis, evidence in fusion_clocks[-1]["axes"].items()
                    }
                tracks[number - 1] = track04
                phase_reference[number] = reference
                evidence04["clocks"].append(audit)
    recovery_report.write(
        output / "synchronization.json", dict(source=source, synchronization=measured)
    )
    algorithm = (
        fullsamp05.ALGORITHM
        if release05
        else fullsamp04.ALGORITHM
        if promoted_second
        else fullsamp03.ALGORITHM
        if promoted
        else fullsamp_publication.ALGORITHM
    )
    fullsamp_publication.render(
        output / "fullsamp-bits.png",
        f"{burst.name} · {source['view']}",
        clocks,
        algorithm_name=algorithm,
    )
    result = dict(
        algorithm_name=algorithm,
        status=status_for(clocks),
        source=source,
        opportunities=sum(c["opportunities"] for c in clocks),
        nominal_frame_intervals=round(len(iq) / sync.TICK),
        seed_count=measured["seed_count"],
        wrong_spacing_seed_count=measured["seed_wrong_spacing_count"],
        acquisition=measured["acquisition"],
        signal_quality=minute_quality.quality(
            dict(
                stats,
                samples_per_rx=len(samples),
                adc_bits=stats["per_frame_statistics"][0]["adc_bits"],
            ),
            measured,
        ),
        accepted_frames=sum(c["accepted_frames"] for c in clocks),
        confirmed_ids=sorted(
            {c["identity"]["id_word"] for c in clocks if c["identity"]["id_word"] is not None}
        ),
        motion_epoch_seconds_from_view_start=source["duration_s"] / 2,
        clocks=clocks,
    )
    schema = (
        "leo.rooftop-profile-fullsamp/v4"
        if release05
        else "leo.rooftop-profile-fullsamp/v3"
        if promoted_second
        else "leo.rooftop-profile-fullsamp/v2"
        if promoted
        else "leo.rooftop-profile-fullsamp/v1"
    )
    primary = dict(schema=schema, **result)
    write(output / "fullsamp.json", primary)
    if promoted_second:
        recovery_report.write(output / "fullsamp04.json", evidence04)
        fullsamp04_plots.render(output, evidence04)
    if release05:
        xyz_decision_audit.publish(output, burst.name, decision_clocks)
        recovery_report.write(
            output / "xyz-offset-witnesses.json",
            dict(
                schema="leo.rooftop-xyz-offset-witnesses/v1",
                recording=burst.name,
                nominal_directory_bytes=24,
                clocks=offset_clocks,
            ),
        )
        fusion = dict(
            schema="leo.rooftop-fullsamp05/v1",
            algorithm_name=algorithm,
            baseline_algorithm=fullsamp04.ALGORITHM,
            recording=burst.name,
            source=source,
            clocks=fusion_clocks,
        )
        recovery_report.write(output / "fullsamp05.json", fusion)
        fs05_diagnostics.publish(output, source, measured, clocks, fusion, direct=direct)
    if second_diagnostics:
        motion_orders = second_motion_order.measure(output, primary, observations=phase_reference)
        orbit_rows = second_orbit.measure(
            burst, primary, catalog_reader=profile_source.fleet.read_pinned_catalog
        )
        second_signal.publish(output, source, measured, clocks, iq, motion_orders, orbit_rows)
        if release05:
            ground_track_report.publish(
                output,
                burst,
                primary,
                orbit_rows,
                catalog_reader=profile_source.fleet.read_pinned_catalog,
                motion_reader=lambda name: json.loads((output / name).read_bytes()),
            )
    return result


def seals(path):
    return {
        p.relative_to(path).as_posix(): digest(p)
        for p in path.rglob("*")
        if p.is_file() and p != path / "sha256.json"
    }


def verify(output, source, *, one_second=False, fullsamp06_shadow=False, replay06=False):
    doc = json.loads((output / "summary.json").read_bytes())
    saved = json.loads((output / "sha256.json").read_bytes())
    expected = (
        (PREVIOUS_SECOND_SCHEMA, FS04_SECOND_SCHEMA, SECOND_SCHEMA,
         FS06_SECOND_SCHEMA, FS07_SECOND_SCHEMA)
        if one_second
        else (PREVIOUS_SCHEMA, SCHEMA)
    )
    if (
        doc["schema"] not in expected
        or doc["source"] != source
        or saved != seals(output)
        or any(p.is_symlink() for p in output.rglob("*"))
    ):
        raise ValueError("profile report source or artifact seal mismatch")
    if fullsamp06_shadow and "full/fullsamp06-shadow.json" not in saved:
        raise ValueError("Existing report has no FULLSAMP06 shadow. Use a new output directory.")
    if replay06 and doc["schema"] != FS06_SECOND_SCHEMA:
        raise ValueError(
            "Existing report uses another algorithm. Use a new FULLSAMP06 output directory."
        )
    if (
        doc["schema"] == FS07_SECOND_SCHEMA
        and not {
            "full/fullsamp07.json",
            "full/fullsamp07-selection.png",
        }
        <= saved.keys()
    ):
        raise ValueError("FULLSAMP07 report is missing its sealed trajectory evidence")
    if doc["schema"] == FS06_SECOND_SCHEMA and not {
        "full/fullsamp06.json", "full/fullsamp06-fallback.json", "full/fullsamp06-fallback.png",
    } <= saved.keys():
        raise ValueError("FULLSAMP06 report is missing its sealed trajectory evidence")
    return doc


def run(
    burst, output, *, allow_development=False, station_root=None, fullsamp06_shadow=False,
    replay06=False,
):
    burst, output = Path(burst).resolve(), Path(output).resolve()
    if (
        output.is_relative_to(burst)
        or burst.is_relative_to(output)
        or output.is_relative_to("/mnt/qnap01")
    ):
        raise ValueError("use a local report directory outside the recording")
    pairs, source, receipt = profile_source.read(burst, allow_development=allow_development)
    one_second = receipt.get("schema") == profile_source.SECOND_SCHEMA
    if (fullsamp06_shadow or replay06) and (not one_second or (fullsamp06_shadow and replay06)):
        raise ValueError("Choose one FULLSAMP06 replay mode on a one-second recording")
    verify_options = dict(
        one_second=one_second, fullsamp06_shadow=fullsamp06_shadow, replay06=replay06
    )
    if output.exists():
        return verify(output, source, **verify_options)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".profile-analysis-", dir=output.parent) as temp:
        stage = Path(temp) / "report"
        stage.mkdir()
        views = {}
        block_cache = None if one_second else {}
        shadow06 = [] if fullsamp06_shadow or replay06 else None
        selected07 = [] if one_second and shadow06 is None else None
        for name, samples, view, stats in profile_source.views(pairs, source, receipt):
            (stage / name).mkdir()
            views[name] = analyze_view(
                burst,
                stage / name,
                samples,
                view,
                stats,
                block_cache=block_cache,
                second_diagnostics=one_second and name == "full",
                release05=one_second and name == "full",
                shadow06=shadow06 if name == "full" else None,
                default06=replay06 and name == "full",
                selected07=selected07 if name == "full" else None,
            )
        result = dict(
            schema=(
                FS07_SECOND_SCHEMA
                if selected07 is not None
                else FS06_SECOND_SCHEMA
                if replay06
                else SECOND_SCHEMA
                if one_second
                else SCHEMA
            ),
            source=source,
            views=views,
            status=views["full"]["status"],
            accepted_frames=views["full"]["accepted_frames"],
        )
        if "causal_fleet_context" in source:
            bounds = source["causal_fleet_context"]["envelope"]
            result["fleet_reference"] = {
                key: bounds[key] for key in ("status", "reason", "catalog_sha256") if key in bounds
            }
        primary = views["full"]["clocks"]
        references = [dict(c, motion=c["reference_motion"]) for c in primary]
        if one_second:
            trajectory_clocks = selected07 if selected07 is not None else shadow06
            if [c["clock"] for c in trajectory_clocks] != [c["clock"] for c in primary]:
                raise ValueError("Trajectory and native frame clock rosters differ")
            from tools.rooftop_burst_replay import fullsamp06
            if fullsamp06_shadow:
                write(
                    stage / "full/fullsamp06-shadow.json",
                    dict(
                        schema="leo.rooftop-fullsamp06-shadow/v1",
                        algorithm_name=fullsamp06.ALGORITHM,
                        method=fullsamp06.METHOD,
                        profile=fullsamp06.ORIGINAL_PROFILE,
                        baseline_algorithm="FULLSAMP05",
                        recording=burst.name,
                        source_manifest_sha256=source["manifest_sha256"],
                        clocks=shadow06,
                    ),
                )
            # Upper-bit predictions have their own held-frame ledger and comparison PNG.
            # The motion-fit comparison uses the same preserved RF fit in both releases.
            result["algorithm_comparison"] = fullsamp_comparison.publish(
                stage,
                burst.name,
                primary,
                primary,
                window_ms=1000,
                baseline_name=fullsamp04.ALGORITHM,
                candidate_name=fullsamp05.ALGORITHM,
            )
            profile_diagnostics.publish(stage, burst, receipt, station_root=station_root)
            lookup = los_publication.publish(
                stage / "full", burst, views["full"]["source"], root=station_root
            )
            if (
                lookup["pending"]
                and station_root is not None
                and output.parent == station_root.resolve() / "reports"
            ):
                # The heavy workers finish out of acquisition order. Mark before rename so a
                # publisher restart cannot lose the request to complete the paired metrics.
                los_publication.mark_pending(station_root, burst.name, lookup["pending"])
            if selected07 is not None:
                from tools.rooftop_burst_replay import fullsamp07_publication

                trajectory = fullsamp07_publication.publish(
                    stage / "full", burst.name, source["manifest_sha256"], selected07
                )
            elif replay06:
                from tools.rooftop_burst_replay import fullsamp06_publication

                trajectory = dict(
                    algorithm_name=fullsamp06.ALGORITHM,
                    profile=fullsamp06.RECOMMENDED,
                    artifact="full/fullsamp06.json",
                    evidence="full/fullsamp06-fallback.json",
                    figure="full/fullsamp06-fallback.png",
                )
                write(stage / trajectory["artifact"], dict(
                    schema="leo.rooftop-fullsamp06/v1",
                    algorithm_name=fullsamp06.ALGORITHM,
                    profile=fullsamp06.RECOMMENDED,
                    original_profile=fullsamp06.ORIGINAL_PROFILE,
                    recording=burst.name,
                    source_manifest_sha256=source["manifest_sha256"],
                    clocks=shadow06,
                ))
                fullsamp06_publication.publish(stage / "full", burst.name, shadow06)
            if selected07 is not None or replay06:
                result["trajectory_analysis"] = trajectory
                views["full"].update(
                    algorithm_name=trajectory["algorithm_name"],
                    legacy_clock_metrics_algorithm=fullsamp05.ALGORITHM,
                    trajectory_analysis=trajectory,
                )
                write(
                    stage / "full/fullsamp.json",
                    dict(
                        schema="leo.rooftop-profile-fullsamp/v6"
                        if selected07 is not None
                        else "leo.rooftop-profile-fullsamp/v5",
                        **views["full"],
                    ),
                )
        else:
            result["algorithm_comparison"] = fullsamp_comparison.publish(
                stage, burst.name, references, primary, window_ms=400
            )
            duration_views = dict(
                views,
                full=dict(
                    views["full"], algorithm_name=fullsamp_publication.ALGORITHM, clocks=references
                ),
            )
            result["comparison"] = profile_comparison.compare_views(duration_views, stage)
            profile_comparison.render(stage / "window-comparison.png", result["comparison"])
        write(stage / "summary.json", result)
        write(stage / "sha256.json", seals(stage))
        try:
            stage.rename(output)
        except OSError:
            if not output.is_dir():
                raise
            return verify(output, source, **verify_options)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-development-radio", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--fullsamp06-shadow",
        action="store_true",
        help="replay the historical FULLSAMP05 report with its original FULLSAMP06 shadow",
    )
    mode.add_argument(
        "--replay-fullsamp06", action="store_true", help="replay the released FULLSAMP06 profile"
    )
    args = parser.parse_args()
    result = run(
        args.recording,
        args.output,
        allow_development=args.allow_development_radio,
        fullsamp06_shadow=args.fullsamp06_shadow,
        replay06=args.replay_fullsamp06,
    )
    for name, view in result["views"].items():
        print(f"{name}: {view['accepted_frames']} strict starts, {len(view['clocks'])} clocks")


if __name__ == "__main__":
    main()
