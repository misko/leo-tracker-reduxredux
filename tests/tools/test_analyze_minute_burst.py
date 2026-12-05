import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from tools import analyze_minute_burst as worker
from tools.rooftop_burst_replay import minute_fields as fields


def test_reconcile_requires_full_nonconflicting_read():
    full = dict(low15=12, low16=32780)
    short = dict(low15=12, low16=None)
    missing = dict(low15=None, low16=None)
    assert fields.reconcile_ids({"seed": full, "refined": missing})["low16"] == 32780
    assert fields.reconcile_ids({"seed": short, "refined": short})["status"] == "low15_only"
    assert (
        fields.reconcile_ids({"seed": full, "refined": dict(low15=11)})["status"]
        == "conflicting_reads"
    )
    assert fields.reconcile_ids({"seed": missing, "refined": missing})["status"] == "abstain"


def test_stable_bits_deduplicate_estimators_and_abstain_if_they_disagree():
    methods = {
        "a": {"target": [dict(bit=63, value=1), dict(bit=62, value=0)]},
        "b": {
            "target": [dict(bit=63, value=1), dict(bit=62, value=1)],
            "wrong_symbol": [dict(bit=58, value=0)],
        },
    }
    assert worker.stable_calls({"methods": methods}) == [dict(bit=63, value=1, methods=["a", "b"])]


def test_bit_consensus_excludes_held_frames_and_masks_ties():
    signed = np.array([[-1.0, 1.0], [1.0, np.nan], [1.0, 1.0], [-1.0, -1.0], [-1.0, -1.0]])
    slots = np.array([0, 1, 3, 4])
    folds = np.array([1, 0, 0, 1])
    ref = fields.held_consensus(signed, slots, folds)
    np.testing.assert_array_equal(ref[2], [np.nan, np.nan])
    np.testing.assert_array_equal(ref[0], [np.nan, -1])
    np.testing.assert_array_equal(ref[1], [-1, np.nan])
    np.testing.assert_array_equal(ref[0], ref[4])
    np.testing.assert_array_equal(ref[1], ref[3])


@pytest.mark.parametrize("mode", ["manual", "slow_attack"])
def test_no_clock_publication_is_atomic_repeatable_and_verified(tmp_path, monkeypatch, mode):
    burst = tmp_path / "arbitrary-group-02"
    output = tmp_path / "reports" / burst.name
    burst.mkdir()
    # The pinned recorder retains its unused manual default in slow-attack configuration.
    manual = mode == "manual"
    config = dict(
        configuration=dict(gain_mode=mode, manual_gain_db=30 if manual else 40),
        attestation=dict(gain_mode=mode, hardware_gain_db=30 if manual else 55),
        post_capture_attestation=dict(gain_mode=mode, hardware_gain_db=30 if manual else 32),
    )
    (burst / "capture.json").write_text(json.dumps(config))
    receipt = dict(
        source_capture_sha256=worker.digest(burst / "capture.json"),
        adc_bits=12,
        samples_per_rx=5,
        per_frame_statistics=[
            dict(
                adc_bits=12,
                complex_samples=5,
                components=10,
                energy_sum=5,
                clipped_complex_samples=0,
                peak_abs_component=1,
            )
        ],
        sample_rate_hz=60_000_000,
        gain_mode=mode,
    )
    if manual:
        receipt["manual_gain_db"] = 30
    (burst / "verified.json").write_text(json.dumps(receipt))
    source = dict(
        path=str(burst),
        center_hz=1328046875,
        manifest_sha256=worker.digest(burst / "capture.json"),
        verified_sha256=worker.digest(burst / "verified.json"),
        sample_rate_hz=60000000,
        first_sample_sequence=20,
        end_sample_sequence=12000020,
    )
    monkeypatch.setattr(
        worker.fields, "read_science", lambda _: (np.zeros((5, 2), dtype=np.int16), source)
    )
    monkeypatch.setattr(
        worker.sync,
        "recover",
        lambda *args, **kw: dict(
            tracks=[], seed_count=0, seed_wrong_spacing_count=0, acquisition={}
        ),
    )
    result = worker.run(burst, output)
    assert result["status"] == "no_clock" and result["stable_x_bits"] == 0
    assert result["clocks"] == result["confirmed_ids"] == []
    primary = json.loads((output / "fullsamp.json").read_bytes())
    assert primary["schema"] == "leo.rooftop-fullsamp/v1"
    assert primary["manifest_sha256"] == source["manifest_sha256"]
    assert result["algorithm_name"] == primary["algorithm_name"] == "FULLSAMP02"
    assert result["fullsamp"] == {
        "algorithm_name": "FULLSAMP02",
        "status": "no_clock",
        "confirmed_ids": [],
        "clocks": [],
        "bits_png": "fullsamp-bits.png",
    }
    assert all(primary[k] == v for k, v in result["fullsamp"].items())
    with Image.open(output / primary["bits_png"]) as im:
        assert im.format == "PNG" and "FULLSAMP02" in im.info["Title"]
    recovery = json.loads((output / "recovery.json").read_bytes())
    direct_layouts = json.loads(
        (output / recovery["direct_layout_evidence"]["artifact"]).read_bytes()
    )
    assert direct_layouts["schema"] == "leo.rooftop-layout-evidence/v1"
    assert direct_layouts["manifest_sha256"] == source["manifest_sha256"]
    assert (
        direct_layouts["frames"] == [] and direct_layouts["summary"]["marker_candidate_rows"] == 0
    )
    assert recovery["clocks"] == [] and recovery["manifest_sha256"] == source["manifest_sha256"]
    donor = json.loads((output / "donor-evidence.json").read_bytes())
    assert donor["manifest_sha256"] == source["manifest_sha256"]
    assert donor["clocks"] == [] and donor["orbit_by_word"] == {} and donor["channel"] == 2
    assert recovery["tuning"]["actual_if_hz"] == source["center_hz"]
    assert recovery["tuning"]["channel"] == 2 and result["recovery"]["strict_clocks"] == 0
    with Image.open(output / "recovery-spectrum.png") as spectrum:
        assert spectrum.format == "PNG"
    assert result["xy_motion"] == {
        "status": "no_clock",
        "method": "random-frame-xy-motion-v1",
        "measured_clocks": 0,
        "supported_by_clock": [],
    }
    xy_index = json.loads((output / "xy-motion.json").read_bytes())
    assert xy_index["schema"] == "leo.rooftop-xy-motion/v1"
    assert xy_index["manifest_sha256"] == source["manifest_sha256"] and xy_index["clocks"] == []
    assert (output / "xy-motion.png").read_bytes().startswith(b"\x89PNG")
    prior = json.loads((output / "velocity-prior.json").read_bytes())
    assert result["velocity_prior"] == dict(
        method=worker.velocity_prior.METHOD,
        algorithm_name="FULLSAMP01",
        status="no_clock",
        measured_clocks=0,
        supported_by_clock=[],
    )
    assert prior["manifest_sha256"] == source["manifest_sha256"] and prior["clocks"] == []
    for key in ("bits_png", "folds_png"):
        with Image.open(output / prior[key]) as im:
            assert im.format == "PNG" and "FULLSAMP01" in im.info["Title"]
    fit = next(a for a in result["artifacts"] if a["name"] == "random-linear-fits.png")
    assert fit["kind"] == "png" and fit["label"] == "Random-frame and full-window frequency fits"
    assert (output / fit["name"]).read_bytes().startswith(b"\x89PNG")
    capture = json.loads((output / "quality.json").read_bytes())["stages"][0]
    metrics = {row["label"]: row["value"] for row in capture["metrics"]}
    if manual:
        assert metrics["Gain control"] == "Manual" and metrics["Gain"] == 30
    else:
        assert metrics["Gain control"] == "Slow-attack AGC" and "Gain" not in metrics
        assert metrics["RFIC gain before capture"] == 55
        assert metrics["RFIC gain after download"] == 32
    for entry in result["artifacts"]:
        blob = (output / entry["name"]).read_bytes()
        assert entry["byte_count"] == len(blob)
        assert entry["sha256"] == hashlib.sha256(blob).hexdigest()
    assert worker.run(burst, output) == result
    (output / "stable-x-random.json").write_text("{}")
    with pytest.raises(ValueError, match="seal"):
        worker.run(burst, output)


def test_two_clocks_retain_independent_reads_and_fits(tmp_path, monkeypatch):
    # The recovery stage's strict clocks supply the primary RF decisions.
    primaries = [
        dict(
            clock=n,
            origin="strict",
            fullsamp=dict(
                identity=dict(id_word=w, id_bits=16, id_mask="0xffff", id_ones=hex(w)),
                motion=dict(status="insufficient_frames", axes={}),
            ),
        )
        for n, w in enumerate((23, 81), 1)
    ]
    monkeypatch.setattr(worker.recovery_report, "publish", lambda *args: {"clocks": primaries})
    tracks = [
        dict(tag=n, slots=[], full_window_fit={"status": "insufficient training seeds"})
        for n in (23, 79)
    ]
    monkeypatch.setattr(
        worker.sync, "recover", lambda *args, **kw: dict(tracks=tracks, acquisition={})
    )
    monkeypatch.setattr(worker.minute_pyramid, "build", lambda *args, **kw: {})
    monkeypatch.setattr(worker, "FractionalFields", lambda *_: None)
    monkeypatch.setattr(worker.wide, "virtual_receiver", lambda *_: None)
    monkeypatch.setattr(worker, "render_sync", lambda path, *_: path.write_bytes(b"png"))
    data = dict(
        times=np.array([0.001]), eligible=np.array([True]), evidence=np.zeros((1, 3, 4, 64))
    )
    monkeypatch.setattr(fields, "read_track", lambda *_: data)
    monkeypatch.setattr(fields, "number_decision", lambda _, t, **kw: t["tag"])
    monkeypatch.setattr(
        fields,
        "track_products",
        lambda d, n, t, a, i, **kw: dict(
            clock=n, confirmed_id=i, accepted_frames=1, eligible_frames=1
        ),
    )
    # This test exercises publication and sealing with independent decisions for the two clocks.
    models = {key: {"score": [0.25] * 35} for key in ("static", "moving", "free_bit")}

    def motion(_, n, data):
        if n == 2:
            return dict(
                status="insufficient_frames",
                reason="Insufficient eligible frames",
                eligible_frames=1,
                axes={},
            )
        return dict(
            status="analyzed",
            eligible_frames=36,
            bit_indices_lsb0=list(range(29, 64)),
            axes={
                axis: dict(
                    midpoint_m=-1.0,
                    velocity_mps=4321,
                    bands={
                        "fit": {"moving": {"supported_bits": count}},
                    },
                    per_bit=models,
                    consensus_supported_bits=count,
                    consensus_changing_bits=0,
                    consensus_moving_only_bits=0,
                )
                for axis, count in (("X", 3), ("Y", 5))
            },
        )

    monkeypatch.setattr(worker.xy_motion, "analyze", motion)

    def prior(data, legacy):
        if legacy["status"] != "analyzed":
            return {**legacy, "clean_frames": 1}
        return dict(
            status="analyzed",
            clean_frames=36,
            eligible_frames=36,
            axes={
                axis: dict(
                    consensus_supported_bits=len(bits),
                    consensus_changing_bits=1,
                    primary_exact_64=0,
                    velocity_mps=2345,
                    quality={"passes": True},
                    consensus_indices={"supported": bits},
                    reproducible_indices={"supported": bits[1:], "changing": []},
                    target_soft=[[0.1] * 64],
                )
                for axis, bits in (("X", [34, 36, 42]), ("Y", [54, 62]))
            },
        )

    def plots(staging, source, number, result):
        for name in ("bits", "folds"):
            (staging / f"clock-{number:02d}-velocity-{name}.png").write_bytes(b"plot")

    monkeypatch.setattr(worker.velocity_prior, "analyze", prior)
    monkeypatch.setattr(worker, "render_velocity_prior", plots)
    record = worker.analyze(
        tmp_path,
        tmp_path,
        np.zeros((10, 2)),
        dict(
            center_hz=1,
            sample_rate_hz=60_000_000,
            manifest_sha256="0" * 64,
            path=str(tmp_path),
            first_sample_sequence=0,
            end_sample_sequence=12_000_000,
        ),
        {},
        [],
    )
    assert record["confirmed_ids"] == [23, 79] and record["accepted_frames"] == 2
    assert record["fullsamp"]["confirmed_ids"] == [23, 81]
    assert record["fullsamp"]["status"] == "measured"
    primary = json.loads((tmp_path / "fullsamp.json").read_bytes())
    assert primary["clocks"] == record["fullsamp"]["clocks"]
    with pytest.raises(ValueError, match="every strict clock"):
        worker.fullsamp_publication.publish(tmp_path, record["source"], {"clocks": primaries}, 3)
    assert [c["clock"] for c in record["clocks"]] == [1, 2]
    assert all(c["stable_bits"] == [] for c in record["clocks"])
    assert sum(a["name"] == "random-linear-fits.png" for a in record["artifacts"]) == 1
    assert record["xy_motion"]["supported_by_clock"] == [{"clock": 1, "x": 3, "y": 5}]
    assert (
        record["xy_motion"]["status"] == "measured" and record["xy_motion"]["measured_clocks"] == 1
    )
    first, second = [c["xy_motion"] for c in record["clocks"]]
    assert first["axes"]["X"]["velocity_mps"] == 4321 and "per_bit" not in first["axes"]["X"]
    assert second["status"] == "insufficient_frames" and second["axes"] == {}
    index = json.loads((tmp_path / "xy-motion.json").read_bytes())
    for entry in index["clocks"]:
        detail = json.loads((tmp_path / entry["json"]).read_bytes())
        assert detail["schema"] == "leo.rooftop-xy-motion-clock/v1"
        assert detail["clock"] == entry["clock"] and detail["status"] == entry["status"]
        assert detail["manifest_sha256"] == index["manifest_sha256"]
        assert (tmp_path / entry["png"]).read_bytes().startswith(b"\x89PNG")
    assert not (tmp_path / "xy-motion.png").exists()
    detail = json.loads((tmp_path / index["clocks"][0]["json"]).read_bytes())
    assert detail["axes"]["Y"]["per_bit"]["moving"]["score"] == [0.25] * 35
    prior_index = json.loads((tmp_path / "velocity-prior.json").read_bytes())
    assert record["velocity_prior"]["supported_by_clock"] == [dict(clock=1, x=3, y=2)]
    assert prior_index["method"] == worker.velocity_prior.METHOD
    assert (
        prior_index["algorithm_name"] == record["velocity_prior"]["algorithm_name"] == "FULLSAMP01"
    )
    stable = json.loads((tmp_path / "stable-x-random.json").read_bytes())
    assert stable["method"] == "random-frame-stable-x-v1"
    assert all(c["slot"] == [0] and len(c["folds"]) == 3 for c in stable["clocks"].values())
    for entry in prior_index["clocks"]:
        raw = json.loads((tmp_path / entry["json"]).read_bytes())
        assert raw["clock"] == entry["clock"] and raw["schema"] == worker.velocity_prior.SCHEMA
        assert raw["algorithm_name"] == "FULLSAMP01"
        assert raw["manifest_sha256"] == prior_index["manifest_sha256"]
        assert {entry["bits_png"], entry["folds_png"]} <= {a["name"] for a in record["artifacts"]}
    short, abstention = [c["velocity_prior"] for c in record["clocks"]]
    assert short["axes"]["X"]["lower_supported_bits"] == 2
    assert short["axes"]["X"]["reproducible_bits"] == 2 and "target_soft" not in short["axes"]["X"]
    assert abstention["status"] == "insufficient_frames" and not abstention["axes"]


def test_csv_bit_signs_and_matched_ranks_use_the_same_order(tmp_path):
    data = dict(
        times=[0],
        active=[True],
        eligible=[False],
        clipped=[False],
        tested=[False],
        markers=[False],
        phases=[False],
        signed=[np.linspace(-1, 1, 80)],
        joint_x=[np.linspace(1, -1, 64)],
        ranks=[np.arange(64, 0, -1)],
    )
    path = tmp_path / "frames.csv"
    fields.write_csv(path, dict(slots=[dict(target=dict(cfo_hz=-88500))]), data)
    with path.open() as stream:
        (row,) = csv.DictReader(stream)
    assert list(row)[8:24] == [f"ID{i}" for i in range(15, -1, -1)]
    assert row["ID15"] == "-1" and row["X0"] == "1"
    assert row["joint_X63"] == "1" and row["joint_rank_X63"] == "64"
    assert row["joint_X0"] == "-1" and row["joint_rank_X0"] == "1"
    assert row["marker_passed"] == row["x_phase_passed"] == ""


def test_worker_staging_contains_grid_source_and_scientific_modules():
    files = worker.runtime_files()
    assert worker.recovery_report.donor_orbit.SITE.relative_to(worker.ROOT).as_posix() in files
    assert "reports/2026_11_29_rooftop_motion_fit/grid.cc" in files
    assert "tools/rooftop_burst_replay/channel_reference.py" in files
    assert "tools/rooftop_burst_replay/xy_motion.py" in files
    for name in (
        "stable_x_random.py",
        "velocity_prior.py",
        "velocity_plots.py",
        "velocity_scores.cc",
        "velocity_marginals.json",
        "fullsamp07_xyz_velocity_marginals.json",
        "fullsamp07_alternate.py",
        "fullsamp07_production.py",
        "fullsamp07_publication.py",
        "layout_evidence.py",
        "layout_publication.py",
        "shoulder_z.py",
    ):
        assert f"tools/rooftop_burst_replay/{name}" in files
    assert all((worker.ROOT / p).is_file() and not Path(p).is_absolute() for p in files)


def test_legacy_sealed_report_without_xy_motion_remains_readable(tmp_path):
    path = tmp_path / "overview.png"
    path.write_bytes(b"historic image")
    source = {"manifest_sha256": "0" * 64}
    report = {
        "schema": "leo.rooftop-minute-analysis/v1",
        "source": source,
        "artifacts": [
            dict(name=path.name, sha256=worker.digest(path), byte_count=path.stat().st_size)
        ],
    }
    worker.write(tmp_path / "summary.json", report)
    worker.write(tmp_path / "sha256.json", {p.name: worker.digest(p) for p in tmp_path.iterdir()})
    original = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert worker.verify_report(tmp_path, source) == report
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == original
