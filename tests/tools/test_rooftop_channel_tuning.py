"""Channel translation at the physical marker and both decoder apertures."""

import hashlib
import json

import numpy as np
import pytest

from leo.contracts.starlink_frequency import channel_center_if_hz, channel_from_id_if, id_if_hz
from tools import analyze_minute_burst as worker
from tools.rooftop_burst_replay import channel_reference
from tools.rooftop_burst_replay.render import _recording_label


@pytest.mark.parametrize(
    "channel,marker",
    [(1, 1_078_046_875), (2, 1_328_046_875), (3, 1_578_046_875), (4, 1_828_046_875)],
)
def test_physical_marker_and_projected_decoder(channel, marker, tmp_path):
    assert id_if_hz(channel) == marker
    assert channel_center_if_hz(channel) == marker - 3_046_875
    assert channel_from_id_if(marker - 10) == channel_from_id_if(marker + 10) == channel
    with pytest.raises(ValueError):
        channel_from_id_if(marker - 11)

    rate = 60_000_000
    narrow_rate = worker.wide.mr.RATE
    source_center = marker - 3
    legacy_center = worker.wide.mr.ID_CENTERS[channel]
    time = np.arange(24_000) / rate
    tone = 1000 * np.exp(2j * np.pi * (legacy_center - source_center + 125_000) * time)
    pairs = np.column_stack((tone.real, tone.imag)).round().astype("int16")
    raw = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    mixed = worker.wide.virtual_receiver(raw, source_center, narrow_rate, worker.wide.mr.SYNC_BW)
    baseband = mixed[:, 0] + 1j * mixed[:, 1]
    detected_hz = np.angle(np.vdot(baseband[64:-65], baseband[65:-64])) * narrow_rate / (2 * np.pi)
    assert detected_hz == pytest.approx(125_000, abs=3)
    assert np.mean(abs(baseband[64:-64])) > 950

    # The standard worker's fractional FFT and held-out preambles must see the
    # same OFDM bin offsets on every channel, including the measured -3 Hz error.
    (tmp_path / "verified.json").write_text(
        json.dumps(
            {
                "per_frame_statistics": [{"adc_minimum": -2048, "adc_maximum": 2047}],
                "clipped_samples": 0,
            }
        )
    )
    arc = worker.FractionalFields(raw, pairs, {"center_hz": source_center}, tmp_path).arc
    template = worker.sync.marker_aperture(source_center)
    assert arc.carrier == template.carrier == channel_center_if_hz(channel)
    assert arc.center_bin == template.center_bin == pytest.approx(12.5 - 3 / 234_375)
    reference = worker.wide.marker_aperture(id_if_hz(2) - 3, *worker.fields.MEASURED_EDGES)
    knobs = (raw, 2_000.125, -80_000)
    values = channel_reference.products(*knobs, arc)
    assert np.any(values)
    np.testing.assert_array_equal(values, channel_reference.products(*knobs, reference))
    assert f"Ch {channel} " in _recording_label({"path": "/x/burst", "center_hz": source_center})


@pytest.mark.parametrize("invalid", [True, None, 1_080_000_000, 2_078_046_875])
def test_unrelated_if_cannot_be_assigned_to_a_scan_channel(invalid):
    with pytest.raises(ValueError):
        channel_from_id_if(invalid)


def test_verified_science_binds_requested_and_measured_channel(tmp_path, monkeypatch):
    import compare_id  # Imported from the worker's standard report path.

    monkeypatch.setattr(compare_id, "SOURCE_REFILL", 2)
    monkeypatch.setattr(compare_id, "SCIENCE_FRAMES", 1)
    data = np.array([[10, -11], [12, 13]], dtype="<i2").tobytes()
    digest = hashlib.sha256(data).hexdigest()
    (tmp_path / "frame-0000.ci16").write_bytes(data)

    def seal(manifest, receipt):
        encoded = json.dumps(manifest).encode()
        (tmp_path / "capture.json").write_bytes(encoded)
        receipt["source_capture_sha256"] = hashlib.sha256(encoded).hexdigest()
        (tmp_path / "verified.json").write_text(json.dumps(receipt))

    for channel in range(1, 5):
        requested = id_if_hz(channel)
        actual = requested - 3
        manifest = dict(
            configuration=dict(samples_per_frame=2, requested_if_hz=requested),
            frames=[dict(iq_sha256=digest)],
            attestation=dict(actual_if_hz=actual),
            post_capture_attestation=dict(actual_if_hz=actual),
        )
        receipt = dict(
            schema="spf.rooftop-continuous-id-verification/v1",
            verified=True,
            sealed_before_download=True,
            consecutive_hardware_counters=True,
            no_observed_overrun=True,
            rx_restored=True,
            frames=1,
            iq_sha256=[digest],
            sample_rate_hz=60_000_000,
            rf_bandwidth_hz=56_000_000,
            serial=compare_id.SERIAL,
            samples_per_rx=2,
            iq_bytes=8,
            requested_if_hz=requested,
            actual_if_hz=actual,
            first_sample_sequence=32,
            end_sample_sequence=34,
            witness=dict(first_sample_sequence=34),
        )

        seal(manifest, receipt)
        pairs, source = worker.fields.read_science(tmp_path)
        assert source["center_hz"] == actual
        assert pairs.tolist() == [[10, -11], [12, 13]]
        receipt["requested_if_hz"] = id_if_hz(1 if channel != 1 else 2)
        seal(manifest, receipt)
        with pytest.raises(ValueError, match="receiver, channel"):
            worker.fields.read_science(tmp_path)
        receipt["requested_if_hz"] = requested
        manifest["post_capture_attestation"]["actual_if_hz"] = id_if_hz(1 if channel != 1 else 2)
        seal(manifest, receipt)
        with pytest.raises(ValueError, match="receiver, channel"):
            worker.fields.read_science(tmp_path)
