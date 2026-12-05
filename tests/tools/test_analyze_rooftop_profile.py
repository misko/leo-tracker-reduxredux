import json

import numpy as np
import pytest
from PIL import Image

from tools import analyze_minute_burst as minute
from tools import analyze_rooftop_profile as profile
from tools.rooftop_burst_replay import profile_source, velocity_prior, xy_motion
from tools.rooftop_burst_replay.field_soft import BASE, LAYOUT, RECORD_OFFSETS, fields


def test_same_source_views_stop_at_witness_and_preserve_counter_origin():
    pairs = np.arange(34, dtype=np.int16).reshape(17, 2)
    first = 101_000_000_000_000
    receipt = dict(
        frames=16,
        configuration={"samples_per_frame": 1},
        iq_sha256=list(range(16)),
        per_frame_statistics=[dict(clipped_complex_samples=int(i == 15)) for i in range(16)],
    )
    source = dict(capture_first_sample_sequence=first, sample_rate_hz=40)
    full, left, right = list(profile_source.views(pairs, source, receipt))
    assert [v[0] for v in (full, left, right)] == ["full", "first_half", "second_half"]
    for (_, raw, report, stats), (lo, hi) in zip(
        (full, left, right), ((0, 16), (0, 8), (8, 16)), strict=True
    ):
        assert np.shares_memory(raw, pairs)
        np.testing.assert_array_equal(raw, pairs[lo:hi])
        assert report["iq_sha256"] == list(range(lo, hi))
        assert (report["first_sample_sequence"], report["end_sample_sequence"]) == (
            first + lo,
            first + hi,
        )
        assert report["midpoint_s_from_capture"] == pytest.approx((lo + hi) / 80)
        assert stats["clipped_samples"] == (hi == 16)
    assert left[2]["end_sample_sequence"] == right[2]["first_sample_sequence"]


def test_one_second_view_excludes_endpoint_witness_and_preserves_full_motion_epoch():
    pairs = np.arange(82, dtype=np.int16).reshape(41, 2)
    origin = 10**14
    receipt = dict(
        schema=profile_source.SECOND_SCHEMA,
        frames=40,
        configuration={"samples_per_frame": 1},
        iq_sha256=list(range(40)),
        per_frame_statistics=[dict(clipped_complex_samples=int(i == 39)) for i in range(40)],
    )
    source = dict(capture_first_sample_sequence=origin, sample_rate_hz=40)
    ((name, raw, report, stats),) = profile_source.views(pairs, source, receipt)
    assert name == "full"
    assert np.shares_memory(raw, pairs)
    np.testing.assert_array_equal(raw, pairs[:40])
    assert report["end_sample_sequence"] == origin + 40
    assert report["midpoint_sequence"] == origin + 20
    assert report["duration_s"] == 1 and report["midpoint_s_from_capture"] == 0.5
    assert report["iq_sha256"] == list(range(40)) and stats["clipped_samples"] == 1
    ((_, cut, meta, _),) = profile_source.views(
        pairs, source, receipt, ranges=[("400ms-0600", 24, 40)]
    )
    np.testing.assert_array_equal(cut, pairs[24:40])
    assert (meta["first_sample_sequence"], meta["end_sample_sequence"]) == (
        origin + 24,
        origin + 40,
    )
    assert meta["midpoint_s_from_capture"] == 0.8 and meta["duration_s"] == 0.4
    for bounds in ((32, 41), (-1, 7), (4, 4)):
        with pytest.raises(ValueError, match="science refills"):
            list(profile_source.views(pairs, source, receipt, ranges=[("invalid", *bounds)]))
    slots, seed_slots = profile.sync.slot_grid([50_000, 59_970_000], 80_000, 60_000_000)
    np.testing.assert_array_equal(slots, np.arange(750))
    np.testing.assert_array_equal(seed_slots, [0, 749])


def test_xyz_channel_uses_actual_if_and_withholds_d24_id():
    center = profile_source.profile.CENTERS["xyz"] - 3
    arc = profile.wide.marker_aperture(center, *fields.MEASURED_EDGES, channel=2)
    assert arc.capture_center == center
    mask = arc.covered(fields.DATA, 0)
    counts = [mask[BASE + 8 * LAYOUT + RECORD_OFFSETS[key]].sum() for key in ("id", "x", "y", "z")]
    assert counts == [0, 64, 64, 64]
    row = profile.id_decision(None, None, {}, 1, [], None, None)
    assert row["id_bits"] == 0 and row["id_word"] is None
    assert row["status"] == "nominal_id_out_of_band_alternate_layouts_unevaluated"


@pytest.mark.parametrize(
    ("tuning", "bandwidth", "bounds"),
    [
        ("xyz_direct", 56_000_000, fields.MEASURED_EDGES),
        ("xyz_direct_49_68", 49_680_000, (-24_840_000, 24_840_000)),
    ],
)
def test_direct_filter_setting_reaches_blind_sync_and_payload(
    monkeypatch, tuning, bandwidth, bounds
):
    source = dict(center_hz=1_341_810_375, channel=2, tuning=tuning, sample_rate_hz=60_000_000)
    if tuning == "xyz_direct_49_68":
        source["rf_bandwidth_hz"] = bandwidth
    pairs = np.zeros((64, 2), dtype=np.int16)
    iq = np.zeros(len(pairs), dtype=np.complex64)
    stats = dict(
        per_frame_statistics=[dict(adc_minimum=-2048, adc_maximum=2047)], clipped_samples=0
    )
    arc = profile.FractionalFields(iq, pairs, source, None, receipt=stats).arc
    assert (arc.capture_center, arc.width, arc.bounds) == (source["center_hz"], bandwidth, bounds)
    assert (arc.provenance == "nominal_width_only") == (tuning == "xyz_direct_49_68")

    widths = []

    def templates(model, center, width):
        widths.append(width)
        return (np.ones(16), np.ones(16))

    monkeypatch.setattr(profile.sync.wide, "sync_templates", templates)
    measured = profile.sync.recover(iq, source)
    assert measured["tracks"] == []
    assert widths == [bandwidth, bandwidth]


def test_long_motion_fits_interleaved_bins_across_entire_window():
    # A known on-grid trajectory spans both halves with an exact midpoint at 200 ms.
    n = 84
    t = (np.arange(n) + 0.5) * 0.4 / n
    x, v = -2981444.75, -6000.0
    rng = np.random.default_rng(98201)
    evidence = rng.uniform(-0.05, 0.05, (n, 4, 64))
    evidence[:, 0] = velocity_prior.signs(x + v * (t - 0.2))
    groups = np.stack(
        [xy_motion.frame_folds("window", 1, range(n), seed) for seed in xy_motion.SEEDS]
    )
    result = velocity_prior.fit_axis(t, evidence, groups, "X", midpoint_s=0.2)["weighted"]
    np.testing.assert_array_equal(np.asarray(result["fold_velocity_mps"])[:, :, 0], v)
    assert result["primary_exact_64"] == n
    assert all(set(np.unique(g[t > 0.2])) == {0, 1, 2, 3} for g in groups)
    with pytest.raises(ValueError):
        velocity_prior.fit_axis(t, evidence, groups, "X")


def test_minute_cli_dispatches_new_schema_only(tmp_path, monkeypatch):
    rec = tmp_path / "recording"
    rec.mkdir()
    (rec / "verified.json").write_text(json.dumps({"schema": profile_source.SCHEMA}))
    calls = []
    monkeypatch.setattr(profile, "run", lambda *args: calls.append(args) or 123)
    report = tmp_path / "report"
    assert minute.run(rec, report) == 123
    assert calls == [(rec, report)]


def test_one_second_bench_dispatch_preserves_explicit_device_selection(tmp_path, monkeypatch):
    rec = tmp_path / "recording"
    rec.mkdir()
    (rec / "verified.json").write_text(json.dumps({"schema": profile_source.SECOND_SCHEMA}))
    calls = []
    monkeypatch.setattr(profile, "run", lambda *args, **kw: calls.append((args, kw)) or 123)
    report = tmp_path / "report"
    assert minute.run(rec, report, allow_development=True) == 123
    assert calls == [((rec, report), {"allow_development": True})]


def test_full_second_diagnostics_receive_verified_iq_and_clock_inputs(tmp_path, monkeypatch):
    recording = tmp_path / "recording"
    out = tmp_path / "full"
    out.mkdir()
    samples = np.arange(80, dtype="<i2").reshape(40, 2)
    source = {"view": "full", "tuning": "xyz", "sample_rate_hz": 40, "duration_s": 1}
    sync = dict(tracks=[], seed_count=0, seed_wrong_spacing_count=0, acquisition={})
    stats = {"per_frame_statistics": [{"adc_bits": 12}]}
    monkeypatch.setattr(profile.sync, "recover", lambda *args, **kwargs: sync)
    monkeypatch.setattr(profile.minute_quality, "quality", lambda *args: {})
    monkeypatch.setattr(profile.fullsamp_publication, "render", lambda *args, **kwargs: None)
    motion, orbit = {}, {}

    def measure_motion(directory, primary, *, observations):
        assert directory == out and primary == json.loads((out / "fullsamp.json").read_bytes())
        assert observations == {} and primary["algorithm_name"] == "FULLSAMP05"
        return motion

    def measure_orbit(burst, primary, *, catalog_reader):
        assert burst == recording and primary["source"] == source
        assert catalog_reader is profile_source.fleet.read_pinned_catalog
        return orbit

    def publish(directory, observed_source, measured, clocks, iq, motion_orders, orbit_rows):
        assert directory == out and observed_source is source and measured is sync and clocks == []
        np.testing.assert_array_equal(iq, samples[:, 0] + 1j * samples[:, 1])
        assert motion_orders is motion and orbit_rows is orbit
        (out / "velocity-diagnostics.json").write_text("{}")

    monkeypatch.setattr(profile.second_motion_order, "measure", measure_motion)
    monkeypatch.setattr(profile.second_orbit, "measure", measure_orbit)
    monkeypatch.setattr(profile.second_signal, "publish", publish)

    def fusion_diagnostics(directory, origin, measured, clocks, ledger, *, direct):
        assert directory == out and origin is source and measured is sync and clocks == []
        assert ledger == json.loads((out / "fullsamp05.json").read_bytes())
        assert ledger["clocks"] == [] and ledger["baseline_algorithm"] == "FULLSAMP04"
        assert direct == {}

    monkeypatch.setattr(profile.fs05_diagnostics, "publish", fusion_diagnostics)
    result = profile.analyze_view(
        recording, out, samples, source, stats, second_diagnostics=True, release05=True
    )
    assert result["status"] == "no_clock" and (out / "velocity-diagnostics.json").exists()
    offsets = json.loads((out / "xyz-offset-witnesses.json").read_bytes())
    audit = json.loads((out / "xyz-decision-audit.json").read_bytes())
    assert audit["summary"]["status"] == "no_clock"
    assert audit["summary"]["axes"]["X"]["added"] == 0
    assert audit["clocks"] == [] and (out / "xyz-decision-audit.png").is_file()
    assert offsets == dict(
        schema="leo.rooftop-xyz-offset-witnesses/v1",
        recording=recording.name,
        nominal_directory_bytes=24,
        clocks=[],
    )


def test_staged_minute_worker_contains_offline_profile_reader_and_verifier_entrypoint():
    files = set(minute.runtime_files())
    assert {
        "tools/analyze_rooftop_profile.py",
        "tools/rooftop_burst_replay/profile_source.py",
        "tools/rooftop_burst_replay/profile_diagnostics.py",
        "tools/rooftop_burst_replay/buffer_timeline.py",
        "tools/rooftop_burst_replay/minute_clock_curves.py",
        "tools/rooftop_burst_replay/second_signal.py",
        "tools/rooftop_burst_replay/second_signal_plots.py",
        "tools/rooftop_burst_replay/frame_prefix.py",
        "tools/rooftop_burst_replay/preamble_peak.py",
        "tools/rooftop_burst_replay/second_motion_order.py",
        "tools/rooftop_burst_replay/second_orbit.py",
        "tools/rooftop_burst_replay/velocity_scores.cc",
        "tools/rooftop_burst_replay/profile_coordinates.py",
        "tools/rooftop_burst_replay/fullsamp03.py",
        "tools/rooftop_burst_replay/fullsamp04.py",
        "tools/rooftop_burst_replay/fullsamp05.py",
        "tools/rooftop_burst_replay/fullsamp06.py",
        "tools/rooftop_burst_replay/fullsamp06_joint.py",
        "tools/rooftop_burst_replay/fullsamp06_seed.py",
        "tools/rooftop_burst_replay/fullsamp06_carrier.py",
        "tools/rooftop_burst_replay/fullsamp06_scores.cc",
        "tools/rooftop_burst_replay/fullsamp06_carrier_calibration.json",
        "tools/rooftop_burst_replay/offset_witness.py",
        "tools/rooftop_burst_replay/offset_measurements.py",
        "tools/rooftop_burst_replay/fullsamp05_payload.py",
        "tools/rooftop_burst_replay/xyz_decision_audit.py",
        "tools/rooftop_burst_replay/fs05_diagnostics.py",
        "tools/rooftop_burst_replay/fullsamp04_calibration.json",
        "tools/rooftop_burst_replay/fullsamp04_confidence.py",
        "tools/rooftop_burst_replay/quadratic_timing.py",
        "tools/rooftop_burst_replay/fullsamp03_motion.py",
        "tools/rooftop_burst_replay/periodic_fallback.py",
        "tools/rooftop_burst_replay/fullsamp_comparison.py",
        "tools/rooftop_profile400.py",
        "tools/verify_rooftop_second.py",
        "tools/record_rooftop_minute.py",
        "reports/2026_11_29_rooftop_manual_id/manual_trial.py",
        "reports/2026_11_29_v065_rooftop/rooftop_capture.py",
    } <= files


def test_promoted_profile_keeps_duration_comparison_on_the_reference(tmp_path, monkeypatch):
    recording = tmp_path / "recording"
    dest = tmp_path / "report"
    _, source, receipt = None, {"manifest_sha256": "f" * 64}, {}
    monkeypatch.setattr(profile_source, "read", lambda *args, **kwargs: (None, source, receipt))
    names = ("full", "first_half", "second_half")
    monkeypatch.setattr(
        profile_source, "views", lambda *args: [(v, None, {"view": v}, {}) for v in names]
    )

    def fake_view(burst, output, samples, meta, stats, **kwargs):
        assert kwargs["second_diagnostics"] is False
        full = meta["view"] == "full"
        motion = dict(
            status="analyzed",
            eligible_frames=1,
            axes={a: dict(supported_indices=[20], changing_indices=[], bit_frames=1) for a in "XY"},
        )
        c = dict(
            clock=1,
            accepted_eighth_sample_counters=[64],
            identity={"id_word": 32720},
            motion=motion,
            z=dict(artifact="z.json", constant_sign_candidates=0),
        )
        if full:
            c["reference_motion"] = dict(
                motion,
                axes={
                    a: dict(supported_indices=[], changing_indices=[], bit_frames=0) for a in "XY"
                },
            )
        profile.write(
            output / "z.json", dict(constant_sign_candidates=dict(zero_indices=[], one_indices=[]))
        )
        return dict(
            status="measured",
            accepted_frames=1,
            confirmed_ids=[32720],
            clocks=[c],
            algorithm_name="FULLSAMP03" if full else "FULLSAMP02",
        )

    monkeypatch.setattr(profile, "analyze_view", fake_view)
    report = profile.run(recording, dest)
    assert report["schema"] == "leo.rooftop-profile-comparison/v2"
    assert report["comparison"]["algorithm_name"] == "FULLSAMP02"
    assert report["comparison"]["clocks"][0]["fields"]["X"]["supported"]["full"] == []
    comparison = report["algorithm_comparison"]
    assert comparison["clocks"][0]["axes"]["X"]["added_indices"] == [20]
    assert {comparison[k] for k in ("bits_png", "frames_png", "ledger")} <= profile.seals(
        dest
    ).keys()
    assert profile.run(recording, dest) == report


@pytest.mark.parametrize("algorithm", ["FULLSAMP07", "FULLSAMP06", "shadow"])
def test_one_second_summary_seals_the_full_view_and_labels_the_comparison(
    tmp_path, monkeypatch, algorithm
):
    shadow = algorithm == "shadow"
    replay06 = algorithm == "FULLSAMP06"
    recording, dest = tmp_path / "recording", tmp_path / "report"
    source = dict(manifest_sha256="a" * 64, sample_rate_hz=40, capture_first_sample_sequence=841)
    receipt = dict(
        schema=profile_source.SECOND_SCHEMA,
        frames=40,
        configuration={"samples_per_frame": 1},
        iq_sha256=list(range(40)),
        per_frame_statistics=[{"clipped_complex_samples": 0}] * 40,
    )
    raw = np.zeros((41, 2), "<i2")
    monkeypatch.setattr(profile_source, "read", lambda *args, **kwargs: (raw, source, receipt))

    def fake_view(burst, output, samples, view, stats, **kwargs):
        assert kwargs["second_diagnostics"] is True and kwargs["release05"] is True
        assert kwargs["shadow06"] == ([] if shadow or replay06 else None)
        assert kwargs["selected07"] == (None if shadow or replay06 else [])
        assert kwargs["default06"] is replay06
        assert len(samples) == 40 and view["midpoint_s_from_capture"] == 0.5
        for name in (
            "models-and-orbit.png",
            "signal-visibility.png",
            "curvature-vs-fleet.png",
        ):
            (output / name).write_bytes(b"diagnostic")
        los_source = dict(
            view,
            sample_rate_hz=60_000_000,
            channel=2,
            center_hz=1_342_343_748,
            tuning="xyz",
            serial="test",
            duration_s=1.0,
        )
        (output / "velocity-diagnostics.json").write_text(
            json.dumps(
                dict(
                    schema="leo.rooftop-second-velocity-diagnostics/v1",
                    recording=burst.name,
                    channel=2,
                    source_capture_sha256=source["manifest_sha256"],
                    clocks=[],
                )
            )
        )
        return dict(status="no_clock", accepted_frames=0, clocks=[], source=los_source)

    def fake_diagnostics(output, burst, received, *, station_root):
        assert received is receipt and burst == recording and station_root == tmp_path
        for name in ("full/carrier-doppler.png", "full/frame-stretch.png", "buffer-timeline.png"):
            (output / name).write_bytes(b"plot")

    monkeypatch.setattr(profile, "analyze_view", fake_view)
    monkeypatch.setattr(profile.profile_diagnostics, "publish", fake_diagnostics)
    report = profile.run(
        recording, dest, station_root=tmp_path, fullsamp06_shadow=shadow, replay06=replay06
    )
    artifact = dest / "full/fullsamp06-shadow.json"
    assert artifact.is_file() == shadow
    if shadow:
        side = json.loads(artifact.read_bytes())
        assert side["profile"] == "velocity_raw_deep" and side["clocks"] == []
        assert side["source_manifest_sha256"] == source["manifest_sha256"]
    elif replay06:
        ledger = json.loads((dest / "full/fullsamp06.json").read_bytes())
        assert ledger["algorithm_name"] == report["views"]["full"]["algorithm_name"] == "FULLSAMP06"
        assert ledger["clocks"] == []
        assert ledger["profile"] == "original_first_symmetric_xyz"
        assert report["trajectory_analysis"]["profile"] == ledger["profile"]
        assert report["views"]["full"]["legacy_clock_metrics_algorithm"] == "FULLSAMP05"
        with Image.open(dest / report["trajectory_analysis"]["figure"]) as fallback_figure:
            fallback_figure.verify()
        assert (dest / report["trajectory_analysis"]["evidence"]).is_file()
        with pytest.raises(ValueError, match="shadow"):
            profile.run(recording, dest, fullsamp06_shadow=True)
    else:
        selection = report["trajectory_analysis"]
        assert selection["algorithm_name"] == "FULLSAMP07"
        assert report["views"]["full"]["legacy_clock_metrics_algorithm"] == "FULLSAMP05"
        assert selection["predicted_frames"] == selection["native_frames"] == 0
        ledger = json.loads((dest / selection["artifact"]).read_bytes())
        assert ledger["clocks"] == []
        assert ledger["source_manifest_sha256"] == source["manifest_sha256"]
        with Image.open(dest / selection["figure"]) as figure:
            figure.verify()
        with pytest.raises(ValueError, match="another algorithm"):
            profile.run(recording, dest, replay06=True)
    assert {
        "full/carrier-doppler.png",
        "full/frame-stretch.png",
        "buffer-timeline.png",
        "full/models-and-orbit.png",
        "full/signal-visibility.png",
        "full/curvature-vs-fleet.png",
        "full/velocity-diagnostics.json",
        *profile.los_publication.contract.ASSETS,
    } <= set(json.loads((dest / "sha256.json").read_bytes()))
    assert report["schema"] == (
        profile.SECOND_SCHEMA
        if shadow
        else profile.FS06_SECOND_SCHEMA
        if replay06
        else profile.FS07_SECOND_SCHEMA
    )
    assert set(report["views"]) == {"full"}
    assert "comparison" not in report
    comparison = report["algorithm_comparison"]
    assert (comparison["baseline"], comparison["candidate"]) == ("FULLSAMP04", "FULLSAMP05")
    with Image.open(dest / comparison["bits_png"]) as image:
        assert "1000 ms" in image.info["Title"]
    assert profile.run(recording, dest) == report
    (dest / comparison["ledger"]).write_text("{}")
    with pytest.raises(ValueError, match="seal mismatch"):
        profile.run(recording, dest)


@pytest.mark.parametrize("schema", (profile.PREVIOUS_SECOND_SCHEMA, profile.FS04_SECOND_SCHEMA))
def test_preserved_one_second_report_verifies_by_original_seal(tmp_path, schema):
    source = {"manifest_sha256": "a" * 64}
    report = dict(schema=schema, source=source)
    profile.write(tmp_path / "summary.json", report)
    profile.write(tmp_path / "sha256.json", profile.seals(tmp_path))
    assert profile.verify(tmp_path, source, one_second=True) == report


def test_fullsamp03_fallback_values_and_physical_state(monkeypatch):
    from tools.rooftop_burst_replay import fullsamp03, periodic_fallback

    states = np.zeros((3, 4, 3))
    states[:, :, 2] = 2.5
    state = dict(
        m=1.0,
        velocity=2.0,
        quality=True,
        fold_span_mps=0.0,
        midpoint_fold_span_m=0.0,
        local_difference_mps=0.0,
        gain_over_zero=0.2,
        gain_over_reverse=0.2,
    )
    monkeypatch.setattr(profile.motion_candidate, "state_summary", lambda *args: state)
    signs = np.zeros((4, 64), dtype=np.int8)
    signs[:, 63] = [-1, 1, 0, 1]
    physical = dict(
        decisions=signs,
        supported_indices=[63],
        changing_indices=[63],
        states=states,
        held_agreement_by_bit=[0.7] * 64,
    )
    extra = periodic_fallback.PeriodicBit(np.array([1, -1, 0, 0]), ("adjacent",), {})
    inputs = dict(
        time_s=np.arange(4), midpoint=0.2, folds=np.zeros((3, 4)), common=np.zeros((4, 2, 4, 64))
    )
    summary, ledger = fullsamp03.axis_result(physical, {19: extra}, inputs, 0, 2.0)
    assert summary["supported_indices"] == [19, 63] and summary["bit_frames"] == 5
    assert summary["acceleration_mps2"] == 2.5 and summary["midpoint_m"] == 1.0
    assert [int(v, 16) for v in ledger["one_bits_hex"]] == [1 << 63, 1 << 19, 0, 0]
    with pytest.raises(ValueError, match="overlaps"):
        fullsamp03.axis_result(physical, {63: extra}, inputs, 0, 2.0)


def test_bench_requires_opt_in_before_verifier(tmp_path):
    uri, serial = profile_source.DEVELOPMENT
    with pytest.raises(ValueError, match="development radio"):
        profile_source.check_receipt(
            tmp_path, dict(schema=profile_source.SCHEMA, uri=uri, serial=serial)
        )
    (tmp_path / "verified.json").write_text(
        json.dumps(dict(schema=profile_source.SECOND_SCHEMA, uri=uri, serial=serial))
    )
    with pytest.raises(ValueError, match="development radio"):
        profile_source.read(tmp_path)


def test_independent_direct_word_counts_and_motion_abstention(tmp_path):
    full = dict(read_bits=64, conditional_axis_quality=True)
    truncated = dict(read_bits=63, conditional_axis_quality=True)
    weak = dict(read_bits=64, conditional_axis_quality=False)
    data = dict(
        direct_records=[
            dict(slot=1, axes=dict(X=full, Y=truncated, Z=weak)),
            dict(slot=2, axes=dict(X=full, Y=full, Z=full)),
        ],
        words=[],
    )
    result = profile.direct_words(tmp_path, "clock", data)
    assert result["same_frame_complete_xyz_slots"] == [2]
    assert result["complete_axis_frames"] == {"X": 2, "Y": 1, "Z": 1}
    assert (
        json.loads((tmp_path / result["artifact"]).read_bytes())["marker_qualified_layout_rows"]
        == data["direct_records"]
    )
    no_evidence = dict(
        identity={"id_bits": 0},
        z={"constant_sign_candidates": 0},
        direct={"complete_axis_frames": {"X": 0}},
        motion={"axes": {"X": {"quality_passes": False, "supported_bits": 0}}},
    )
    assert profile.status_for([no_evidence]) == "insufficient_data"
    assert profile.status_for([{**no_evidence, "direct": result}]) == "measured"
