"""Read native-verified profile science and derive counter-exact views of one recording."""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

from leo.contracts.starlink_frequency import SECOND_XYZ_RF_BANDWIDTH_HZ, second_xyz_tuning
from tools import rooftop_fleet_context as fleet
from tools import rooftop_profile400 as profile
from tools import verify_rooftop_second as second

SCHEMA = profile.RECEIPT_SCHEMA
SECOND_SCHEMA = second.SCHEMA
DEVELOPMENT = ("ip:192.168.1.15", "104000b29905000e17000800065934759d")


def check_receipt(path, saved, *, allow_development=False):
    host = Path(os.environ.get("PLUTO_V065_PROFILE_SCRIPTS", profile.HOST_TOOLS)).resolve()
    root = Path(profile.__file__).resolve().parents[1]
    if saved.get("schema") != SCHEMA:
        raise ValueError("expected a fixed-burst profile verification receipt")
    if (saved["uri"], saved["serial"]) == DEVELOPMENT and not allow_development:
        raise ValueError("development radio requires explicit offline selection")
    if (saved["uri"], saved["serial"]) == DEVELOPMENT and allow_development:
        # Keep the native verifier in its original development-radio binding.
        for name, expected in profile.HOST_HASHES.items():
            if hashlib.sha256((host / f"{name}.py").read_bytes()).hexdigest() != expected:
                raise ValueError(f"unexpected native verifier source: {name}")
        command = [
            sys.executable,
            str(host / "burst_profile.py"),
            "verify",
            "--directory",
            str(path),
            "--if-hz",
            str(saved["requested_if_hz"]),
            "--gain-mode",
            saved["gain_mode"],
        ]
    else:
        command = [
            sys.executable,
            "-m",
            "tools.rooftop_profile400",
            "verify",
            str(path),
            "--host-tools",
            str(host),
        ]
    # The 200 ms and profile host bindings import modules of the same names.
    # The verifier runs in its own process and can never rebind the science worker.
    raw = subprocess.run(command, cwd=root, check=True, stdout=subprocess.PIPE).stdout
    fresh = json.loads(raw)
    if not fresh.get("verified") or any(saved.get(k) != v for k, v in fresh.items()):
        raise ValueError("profile receipt differs from independent verification")


def read(path, *, allow_development=False, include_fleet_context=True):
    raw = (path / "verified.json").read_bytes()
    receipt = json.loads(raw)
    one_second = receipt.get("schema") == SECOND_SCHEMA
    if one_second:
        development = (receipt["uri"], receipt["serial"]) == DEVELOPMENT
        if development and not allow_development:
            raise ValueError("development radio requires explicit offline selection")
        serial = DEVELOPMENT[1] if development else profile.trial.roof.SERIAL
        if receipt != second.verified_receipt(path, expected_serial=serial):
            raise ValueError("one-second receipt changed during independent verification")
    else:
        check_receipt(path, receipt, allow_development=allow_development)
    cfg = receipt["configuration"]
    n, width = receipt["frames"], cfg["samples_per_frame"]
    rate, count = receipt["sample_rate_hz"], receipt["samples_per_rx"]
    first, end = receipt["first_sample_sequence"], receipt["end_sample_sequence"]
    if one_second:
        channel, tuning = (
            2,
            second_xyz_tuning(receipt["requested_if_hz"], receipt["rf_bandwidth_hz"]),
        )
    else:
        channel, tuning = profile.channel_tuning(receipt["requested_if_hz"])
    if (
        n * width != count
        or count != end - first
        or receipt["witness"]["first_sample_sequence"] != end
        or n != (40 if one_second else 16)
        or n != len(receipt["iq_sha256"])
        or width != 1_500_000
        or rate != 60_000_000
    ):
        raise ValueError("unexpected science interval or endpoint witness")
    pairs = np.empty((count, 2), dtype="<i2")
    for i, expected in enumerate(receipt["iq_sha256"]):
        data = (path / f"frame-{i:04d}.ci16").read_bytes()
        if len(data) != width * 4 or hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"science refill {i} changed after verification")
        pairs[i * width : (i + 1) * width] = np.frombuffer(data, "<i2").reshape(-1, 2)
    source = dict(
        path=str(path.resolve()),
        manifest_sha256=receipt["source_capture_sha256"],
        verified_sha256=hashlib.sha256(raw).hexdigest(),
        sample_rate_hz=rate,
        center_hz=receipt["actual_if_hz"],
        requested_if_hz=receipt["requested_if_hz"],
        channel=channel,
        tuning=tuning,
        serial=receipt["serial"],
        uri=receipt["uri"],
        capture_first_sample_sequence=first,
        capture_end_sample_sequence=end,
    )
    # Existing report seals identify the historical 56 MHz sources without this key.
    if one_second and receipt["rf_bandwidth_hz"] != SECOND_XYZ_RF_BANDWIDTH_HZ:
        source["rf_bandwidth_hz"] = receipt["rf_bandwidth_hz"]
    if one_second and receipt["serial"] == profile.trial.roof.SERIAL and include_fleet_context:
        context = fleet.read(path, source["manifest_sha256"])
        source["causal_fleet_context"] = context
        source["causal_fleet_context_sha256"] = context["sha256"]
    return pairs, source, receipt


def views(pairs, source, receipt, *, ranges=None):
    n = receipt["frames"]
    width = receipt["configuration"]["samples_per_frame"]
    rate = source["sample_rate_hz"]
    if ranges is None:
        ranges = [("full", 0, n)]
        if receipt.get("schema") != SECOND_SCHEMA:
            ranges.extend((("first_half", 0, n // 2), ("second_half", n // 2, n)))
    for name, lo, hi in ranges:
        if not 0 <= lo < hi <= n:
            raise ValueError("slice must be confined to complete verified science refills")
        first = source["capture_first_sample_sequence"] + lo * width
        size = (hi - lo) * width
        samples = pairs[lo * width : hi * width]
        if len(samples) != size:
            raise ValueError("incomplete profile view")
        view = dict(
            source,
            view=name,
            first_refill=lo,
            stop_refill=hi,
            samples=size,
            iq_sha256=receipt["iq_sha256"][lo:hi],
            first_sample_sequence=first,
            end_sample_sequence=first + size,
            duration_s=size / rate,
            midpoint_sequence=first + size // 2,
            midpoint_s_from_capture=(lo * width + size / 2) / rate,
        )
        stats = receipt["per_frame_statistics"][lo:hi]
        yield (
            name,
            samples,
            view,
            dict(
                per_frame_statistics=stats,
                clipped_samples=sum(s["clipped_complex_samples"] for s in stats),
            ),
        )
