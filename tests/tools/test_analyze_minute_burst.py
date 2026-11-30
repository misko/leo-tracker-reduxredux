import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import pytest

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


def test_motion_requires_coverage_in_each_physical_quarter():
    data = dict(
        times=np.array([0.01, 0.02, 0.12]),
        eligible=np.array([True, False, True]),
        evidence=np.zeros((2, 3, 4, 64)),
    )
    result, predictions = fields.held_motion(data)
    assert result == dict(status="insufficient_quarter_coverage", quarter_frames=[1, 0, 1, 0])
    assert np.isnan(predictions).all()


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
    (output / "stable-x.json").write_text("{}")
    with pytest.raises(ValueError, match="seal"):
        worker.run(burst, output)


def test_two_clocks_retain_independent_reads_and_fits(tmp_path, monkeypatch):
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
    monkeypatch.setattr(fields, "number_decision", lambda _, t: t["tag"])
    monkeypatch.setattr(
        fields,
        "track_products",
        lambda d, n, t, a, i: dict(clock=n, confirmed_id=i, accepted_frames=1, eligible_frames=1),
    )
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
    assert [c["clock"] for c in record["clocks"]] == [1, 2]
    assert all(c["stable_bits"] == [] for c in record["clocks"])
    assert sum(a["name"] == "random-linear-fits.png" for a in record["artifacts"]) == 1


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
    assert "reports/2026_11_29_rooftop_motion_fit/grid.cc" in files
    assert "tools/rooftop_burst_replay/channel_reference.py" in files
    assert all((worker.ROOT / p).is_file() and not Path(p).is_absolute() for p in files)
