import hashlib
import json
import zlib

import pytest

from leo.contracts.starlink_frequency import DIRECT_XYZ_IF_HZ
from tools import verify_rooftop_second as direct


def native(seq, start, *, stream=123, missing=0):
    head = direct.SPC1.pack(
        0x31435053,
        1,
        80,
        7,
        0x200010,
        stream,
        seq,
        start,
        missing,
        direct.WIDTH,
        4 * direct.WIDTH,
        3,
        direct.RATE,
        2,
        0,
        0,
        0,
    )
    return head[:-4] + zlib.crc32(head[:-4]).to_bytes(4, "little")


@pytest.fixture
def completed(tmp_path, monkeypatch):
    # Exercise each science refill and the endpoint with short deterministic fixture buffers.
    monkeypatch.setattr(direct, "WIDTH", 2)
    monkeypatch.setitem(direct.PROFILE, "samples_per_frame", 2)
    uri, serial = next(iter(direct.RECEIVERS.items()))
    stage = dict(
        rfic_rate_hz=direct.RATE,
        fpga_rate_hz=direct.RATE,
        fpga_decimation=1,
        adc_gp_control=0,
        rx_fir_enabled=False,
        capture_rates_available_hz=[direct.RATE, direct.RATE // 8],
        actual_if_hz=1_342_343_748,
        rf_bandwidth_hz=56_000_000,
        gain_mode="manual",
        hardware_gain_db=30,
        rx_path_rates="RXSAMP:60000000",
        physical_scan_channels=["voltage0", "voltage1"],
        sample_size=4,
        formats=[dict(length=16, bits=12, shift=0, is_signed=True, is_be=False, repeat=1)] * 2,
    )
    caps = dict(hw_serial=serial, fw_version="v0.65-plutoplus-spf-wideband-fixed")
    caps.update(
        {"iio,buffer-counter-metadata": "1", "iio,buffer-direct-async-exact-kernel-queue": "1"}
    )
    frames = []
    for i in range(direct.REFILLS):
        metadata = native(i + 5, 18_000 + i * 2)
        iq = bytes([i, 0]) + bytes(4) + (2047 if i in (2, 40) else 0).to_bytes(2, "little")
        (tmp_path / f"frame-{i:04d}.ci16").write_bytes(iq)
        (tmp_path / f"frame-{i:04d}.metadata.bin").write_bytes(metadata)
        frames.append(
            dict(
                returned_monotonic_ns=10 + 2 * i,
                host_copy_finished_monotonic_ns=11 + 2 * i,
                iq_sha256=hashlib.sha256(iq).hexdigest(),
                metadata_sha256=hashlib.sha256(metadata).hexdigest(),
            )
        )
    manifest = dict(
        schema="spf.liveoffload-attempt/v1",
        configuration=dict(direct.PROFILE, uri=uri, serial=serial),
        capabilities=caps,
        attestation=stage,
        post_capture_attestation=dict(stage),
        frames=frames,
        restoration=dict(
            verified=True, expected={"kernel_buffers": 4}, observed={"kernel_buffers": 4}
        ),
        arm_monotonic_ns=1,
        open_returned_monotonic_ns=2,
        buffer_closed_monotonic_ns=100,
        context_closed_monotonic_ns=102,
    )
    (tmp_path / "capture.json").write_text(json.dumps(manifest))
    return tmp_path, manifest


def test_fixed_science_witness_geometry():
    assert (direct.WIDTH, direct.SCIENCE, direct.RATE, direct.REFILLS) == (
        1_500_000,
        40,
        60_000_000,
        41,
    )
    assert direct.WIDTH * direct.SCIENCE * 4 == 240_000_000
    assert direct.PROFILE["requested_dma_buffers"] == 32


def test_balanced_if_requires_matching_pre_and_post_hardware_readbacks(completed):
    directory, manifest = completed
    manifest["configuration"]["requested_if_hz"] = DIRECT_XYZ_IF_HZ
    manifest["attestation"]["actual_if_hz"] = DIRECT_XYZ_IF_HZ - 3
    manifest["post_capture_attestation"]["actual_if_hz"] = DIRECT_XYZ_IF_HZ - 3
    (directory / "capture.json").write_text(json.dumps(manifest))
    receipt = direct.verify(directory)
    assert receipt["requested_if_hz"] == DIRECT_XYZ_IF_HZ
    assert receipt["actual_if_hz"] == DIRECT_XYZ_IF_HZ - 3
    manifest["post_capture_attestation"]["actual_if_hz"] += 1
    (directory / "capture.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="tuning"):
        direct.verify(directory)


@pytest.mark.parametrize("bad_stage", [None, "attestation", "post_capture_attestation"])
def test_tight_bandwidth_needs_exact_readback_at_both_ends(completed, bad_stage):
    directory, manifest = completed
    manifest["configuration"].update(requested_if_hz=DIRECT_XYZ_IF_HZ, rf_bandwidth_hz=49_680_000)
    for name in ("attestation", "post_capture_attestation"):
        manifest[name].update(actual_if_hz=DIRECT_XYZ_IF_HZ - 3, rf_bandwidth_hz=49_680_000)
    if bad_stage is not None:
        manifest[bad_stage]["rf_bandwidth_hz"] += 1
    (directory / "capture.json").write_text(json.dumps(manifest))
    if bad_stage is None:
        receipt = direct.verify(directory)
        assert (
            receipt["rf_bandwidth_hz"] == receipt["configuration"]["rf_bandwidth_hz"] == 49_680_000
        )
        assert receipt["sample_rate_hz"] == 60_000_000
    else:
        with pytest.raises(ValueError, match="RF bandwidth"):
            direct.verify(directory)


def test_receipt_is_bound_to_science_and_witness(completed):
    path, manifest = completed
    receipt = direct.verify(path, expected_serial=manifest["configuration"]["serial"])
    assert receipt["samples_per_rx"] == 80
    assert receipt["actual_if_hz"] == 1_342_343_748
    assert receipt["witness"]["first_sample_sequence"] == receipt["end_sample_sequence"] == 18_080
    assert (
        receipt["clipped_samples"]
        == receipt["witness"]["statistics"]["clipped_complex_samples"]
        == 1
    )
    assert len(receipt["iq_sha256"]) == 40 and len(receipt["per_frame_statistics"]) == 40
    assert receipt["witness"]["iq_sha256"] not in receipt["iq_sha256"]
    (path / "verified.json").write_text(json.dumps(receipt))
    assert direct.verified_receipt(path) == receipt
    receipt["end_sample_sequence"] -= 1
    (path / "verified.json").write_text(json.dumps(receipt))
    with pytest.raises(ValueError, match="saved one-second receipt"):
        direct.verified_receipt(path)


@pytest.mark.parametrize(
    "kind,match",
    [
        ("remove", "inventory"),
        ("duplicate_iq", "duplicates"),
        ("short", "byte count"),
        ("corrupt_iq", "hash"),
        ("crc", "CRC"),
        ("stream", "discontinuity"),
        ("seq", "discontinuity"),
        ("end", "discontinuity"),
        ("gap", "header"),
        ("false_metadata_hash", "hash"),
        ("substitute_record", "discontinuity"),
    ],
)
def test_rejects_corrupt_or_incomplete_evidence(completed, kind, match):
    path, manifest = completed
    # Damage the witness deliberately: a valid-looking 40-refill science prefix must still fail.
    iq = path / "frame-0040.ci16"
    meta = path / "frame-0040.metadata.bin"
    last = manifest["frames"][-1]
    if kind == "remove":
        iq.unlink()
    elif kind == "duplicate_iq":
        iq.write_bytes((path / "frame-0039.ci16").read_bytes())
        last["iq_sha256"] = hashlib.sha256(iq.read_bytes()).hexdigest()
    elif kind == "short":
        iq.write_bytes(iq.read_bytes()[:-4])
    elif kind == "corrupt_iq":
        iq.write_bytes(bytes(8))
    elif kind == "false_metadata_hash":
        last["metadata_sha256"] = "bad hash"
    else:
        altered = {
            "crc": meta.read_bytes()[:-4] + bytes(4),
            "stream": native(45, 18_080, stream=999),
            "seq": native(44, 18_080),
            "end": native(45, 18_081),
            "gap": native(45, 18_080, missing=1),
            "substitute_record": (path / "frame-0039.metadata.bin").read_bytes(),
        }[kind]
        meta.write_bytes(altered)
        last["metadata_sha256"] = hashlib.sha256(altered).hexdigest()
    (path / "capture.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match=match):
        direct.verify(path)


@pytest.mark.parametrize(
    "location,key,value",
    [
        ("configuration", "drop_backlog", True),
        ("configuration", "requested_dma_buffers", 4),
        ("configuration", "requested_if_hz", 1_328_046_875),
        ("configuration", "rf_bandwidth_hz", 49_680_000),  # Only admitted at the direct IF.
        ("configuration", "rf_bandwidth_hz", 50_000_000),
        ("configuration", "gain_mode", "slow_attack"),
        ("attestation", "physical_scan_channels", ["voltage2", "voltage3"]),
        ("post_capture_attestation", "hardware_gain_db", 20),
        ("capabilities", "hw_serial", "other"),
        ("restoration", "verified", False),
    ],
)
def test_rejects_unqualified_profile(completed, location, key, value):
    path, manifest = completed
    manifest[location][key] = value
    (path / "capture.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        direct.verify(path)
