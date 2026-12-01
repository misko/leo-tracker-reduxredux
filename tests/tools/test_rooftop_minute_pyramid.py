import hashlib
import json

import pytest

from tools import backfill_rooftop_quality as backfill
from tools.rooftop_burst_replay import minute_pyramid


@pytest.mark.parametrize(
    "seeds,peaks,phrase",
    [
        (0, 0, "No coarse peak"),
        (0, 1, "1 coarse peak"),
        (8, 46, "requires at least 12"),
    ],
)
def test_blind_search_stops_at_measured_gate(seeds, peaks, phrase):
    receipt = dict(
        source_capture_sha256="verified",
        adc_bits=12,
        samples_per_rx=3,
        sample_rate_hz=60_000_000,
        actual_if_hz=1_578_046_872,
        manual_gain_db=30,
        per_frame_statistics=[
            dict(
                adc_bits=12,
                complex_samples=3,
                components=6,
                energy_sum=6,
                clipped_complex_samples=0,
                peak_abs_component=1,
            )
        ],
    )
    measured = dict(
        tracks=[],
        seed_count=seeds,
        seed_wrong_spacing_count=0,
        acquisition={"target": {"coarse_peaks": peaks}},
    )
    cp = dict(positive_quarters=4, tested_quarters=4)
    out = minute_pyramid.build(receipt, measured, [], [], cp, [])
    assert phrase in out["diagnosis"]
    assert out["seed_pairs"] == seeds and out["preamble_sinr_db"] is None
    stages = {s["key"]: s for s in out["stages"]}
    capture = {row["label"]: row["value"] for row in stages["capture"]["metrics"]}
    assert capture["Starlink channel"] == 3
    assert capture["Measured IF"] == 1_578.046872
    assert stages["clock"]["state"] == ("stop" if seeds else "unreached")
    assert {stages[k]["state"] for k in ("frames", "id", "x")} == {"unreached"}
    assert all(m["value"] is None for m in stages["x"]["metrics"])
    prefix = next(
        m for m in stages["rf"]["metrics"] if m["label"] == "Cyclic prefix above controls"
    )
    assert prefix["value"] == "4 / 4 time intervals"
    assert "measured in that interval" in prefix["detail"]
    assert "random splits" not in str(stages["x"]["metrics"])
    new = minute_pyramid.build(
        receipt, measured, [], [], cp, [], stable_x_method="random-frame-stable-x-v1"
    )
    stable = next(
        m
        for s in new["stages"]
        if s["key"] == "x"
        for m in s["metrics"]
        if m["label"] == "Stable X bits per clock"
    )
    assert "every held-out fold" in stable["detail"]


def test_backfill_requires_report_digest_before_reading_science(tmp_path):
    key = "20261129T191418Z-02"
    report = tmp_path / "reports" / key
    report.mkdir(parents=True)
    (report / "summary.json").write_text("{}")
    (report / "sha256.json").write_text(
        json.dumps({"summary.json": hashlib.sha256(b"x").hexdigest()})
    )
    with pytest.raises(ValueError, match="digest mismatch"):
        backfill.supplement(tmp_path, key)
    assert not (tmp_path / "reports" / ".quality-v1").exists()


def test_scheduled_gain_attests_mode_and_manual_setpoint():
    manifest = dict(
        configuration=dict(gain_mode="manual", manual_gain_db=30),
        attestation=dict(gain_mode="manual", hardware_gain_db=30),
        post_capture_attestation=dict(gain_mode="manual", hardware_gain_db=31),
    )
    with pytest.raises(ValueError, match="verified 30 dB"):
        minute_pyramid.verified_gain_metrics(manifest, dict(gain_mode="manual", manual_gain_db=30))
    with pytest.raises(ValueError, match="gain mode"):
        minute_pyramid.verified_gain_metrics(manifest, {"gain_mode": "slow_attack"})
    for row in manifest.values():
        row["gain_mode"] = "slow_attack"
    with pytest.raises(ValueError, match="fixed gain"):
        minute_pyramid.verified_gain_metrics(
            manifest, dict(gain_mode="slow_attack", manual_gain_db=30)
        )
    del manifest["attestation"]["hardware_gain_db"]
    result = minute_pyramid.verified_gain_metrics(manifest, {"gain_mode": "slow_attack"})
    assert result[1]["value"] is None
    assert result[2]["value"] == 31
