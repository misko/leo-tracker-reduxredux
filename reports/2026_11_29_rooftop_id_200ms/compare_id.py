"""Compare a counter-verified 200 ms rooftop ID recording and its four disjoint quarters."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

from leo.contracts.starlink_frequency import channel_from_id_if, id_if_hz

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
    str(HERE.parent / s)
    for s in (
        "2026_11_27_xyz_anchor",
        "2026_11_29_xyz_legacy_id",
        "2026_11_29_xyz_legacy_id/replay",
        "2026_11_29_xyz_legacy_id/reference",
    )
]
from id_anchor import frame_report  # noqa: E402
from legacy_replay import SOURCE_RATE, mr, valid  # noqa: E402
from legacy_replay import virtual_receiver as project_receiver  # noqa: E402
from replay_positive import clock_samples  # noqa: E402
from short_clock import GOOD, GOOD_SHA, STRONG, STRONG_SHA, blind_short  # noqa: E402

MARKER_IF = id_if_hz(2)
ID_IF = mr.ID_CENTERS[2]
SCIENCE_FRAMES = 8
SOURCE_REFILL = 1_500_000
QUARTER = mr.RATE // 20
SERIAL = "1040005e0b100007100010000bf33a5d4d"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def virtual_receiver(raw, source_center, rate, width):
    """Mix the measured RFIC IF to the legacy decoder's narrow ID aperture."""
    channel = channel_from_id_if(source_center)
    return project_receiver(raw, source_center, rate, width, target_if_hz=mr.ID_CENTERS[channel])


def read_science(path):
    raw_manifest = (path / "capture.json").read_bytes()
    manifest = json.loads(raw_manifest)
    raw_receipt = (path / "verified.json").read_bytes()
    receipt = json.loads(raw_receipt)
    if (
        receipt.get("schema") != "spf.rooftop-continuous-id-verification/v1"
        or receipt["source_capture_sha256"] != sha(raw_manifest)
        or not all(
            receipt[k] is True
            for k in (
                "verified",
                "sealed_before_download",
                "consecutive_hardware_counters",
                "no_observed_overrun",
                "rx_restored",
            )
        )
    ):
        raise ValueError("required counter-verified manifest and receipt disagree")
    config = manifest["configuration"]
    requested = receipt["requested_if_hz"]
    actual = receipt["actual_if_hz"]
    channel = channel_from_id_if(actual)
    if (
        receipt["frames"] != SCIENCE_FRAMES
        or len(receipt["iq_sha256"]) != SCIENCE_FRAMES
        or receipt["sample_rate_hz"] != SOURCE_RATE
        or receipt["rf_bandwidth_hz"] != 56_000_000
        or requested != id_if_hz(channel)
        or config.get("requested_if_hz", requested) != requested
        or any(
            manifest.get(key, {}).get("actual_if_hz", actual) != actual
            for key in ("attestation", "post_capture_attestation")
        )
        or receipt["serial"] != SERIAL
        or config["samples_per_frame"] != SOURCE_REFILL
        or receipt["samples_per_rx"] != SCIENCE_FRAMES * SOURCE_REFILL
        or receipt["end_sample_sequence"] - receipt["first_sample_sequence"]
        != receipt["samples_per_rx"]
        or receipt["iq_bytes"] != 4 * receipt["samples_per_rx"]
        or receipt["witness"]["first_sample_sequence"] != receipt["end_sample_sequence"]
    ):
        raise ValueError("unexpected receiver, channel, contiguous payload, or endpoint witness")
    pieces = []
    for i, expected in enumerate(receipt["iq_sha256"]):
        data = (path / f"frame-{i:04d}.ci16").read_bytes()
        if (
            len(data) != SOURCE_REFILL * 4
            or expected != manifest["frames"][i]["iq_sha256"]
            or sha(data) != expected
        ):
            raise ValueError(f"size or digest mismatch for science refill {i}")
        pieces.append(data)
    pairs = np.frombuffer(b"".join(pieces), "<i2").reshape(-1, 2)
    source = dict(
        path=str(path.resolve()),
        manifest_sha256=sha(raw_manifest),
        verified_sha256=sha(raw_receipt),
        iq_sha256=receipt["iq_sha256"],
        first_sample_sequence=receipt["first_sample_sequence"],
        end_sample_sequence=receipt["end_sample_sequence"],
        center_hz=receipt["actual_if_hz"],
        sample_rate_hz=SOURCE_RATE,
    )
    return pairs, source


def decision(result):
    d = result["decision"]
    low15 = d["number"]
    low16 = (
        result.get("next_id_bit", {}).get("first_slot", {}).get("contiguous_low16")
        if low15 is not None
        else None
    )
    fits = d.get("primary_fits", {})
    words = [v[k] for v in fits.values() for k in ("early_number", "late_number")]
    agreement_mask = 0
    if len(words) == 4:
        agreement_mask = (~(int(np.bitwise_or.reduce([w ^ words[0] for w in words])))) & 0x7FFF
    return dict(
        low15=low15,
        low16=low16,
        accepted_mask=0xFFFF if low16 is not None else 0x7FFF if low15 is not None else 0,
        four_fit_agreement_mask=agreement_mask,
        four_fit_agreement_value=(words[0] & agreement_mask) if words else 0,
        decision=d,
        control_and_target_fits=result.get("fits", {}),
        next_bit=result.get("next_id_bit"),
    )


def full_track(track):
    timing = (
        "frames",
        "score",
        "cfo_hz",
        "slope_ppm",
        "first_frame_sample",
        "last_frame_sample",
        "sync_mean_pss_sss",
    )
    return {**{k: track[k] for k in timing}, **decision(track)}


def read_id_band(narrow, *, separate_quarters=None, channel=2):
    if narrow.shape != (4 * QUARTER, 2):
        raise ValueError("expected exactly 200 ms of legacy complex IQ")
    center = mr.ID_CENTERS[channel]
    full = mr.decode(narrow, mr.RATE, mr.SYNC_BW, center, 0, 0, channel=channel)
    clocks = [clock_samples(t) for t in full["tracks"]]
    for t, grid in zip(full["tracks"], clocks, strict=True):
        if abs(grid[-1] - t["last_frame_sample"]) > 0.001:
            raise ValueError("clock grid does not reproduce fitted final frame time")
    quarters = []
    for i in range(4):
        start = i * QUARTER
        data = (
            narrow[start : start + QUARTER] if separate_quarters is None else separate_quarters[i]
        )
        if data.shape != (QUARTER, 2):
            raise ValueError("each quarter must contain exactly 50 ms on the ID grid")
        standard = mr.decode(data, mr.RATE, mr.SYNC_BW, center, 0, start, channel=channel)
        short = blind_short(data, with_evidence=True)
        short_tracks = []
        for t in short["tracks"]:
            if mr.narrow_coverage([t["cfo_hz"]], mr.SYNC_BW):
                outcome = decision(t["full_report"])
            else:
                outcome = decision(
                    dict(decision=dict(number=None, status="insufficient measured ID/control band"))
                )
            short_tracks.append(
                dict(
                    epochs=t["epochs"],
                    cfo_hz=t["cfo_hz"],
                    fold_score=t["fold_score"],
                    first_frame_sample=t["first_frame_sample"],
                    last_frame_sample=t["last_frame_sample"],
                    **outcome,
                )
            )
        transfers = []
        for n, (track, grid) in enumerate(zip(full["tracks"], clocks, strict=True)):
            local = grid - start
            local = local[valid(local, len(data))]
            freq = np.full(len(local), track["cfo_hz"])
            if len(local) < 16 or not mr.narrow_coverage(freq, mr.SYNC_BW):
                report = dict(
                    decision=dict(number=None, status="insufficient epochs or ID/control band")
                )
            else:
                report = frame_report(data, local, freq)
            transfers.append(dict(parent_clock=n, epochs=len(local), **decision(report)))
        quarters.append(
            dict(
                quarter=i + 1,
                id_band_start_sample=start,
                blind_searchable=standard["searchable"],
                blind_epochs=standard["integrated_frames"],
                blind_tracks=[full_track(t) for t in standard["tracks"]],
                short_blind_tracks=short_tracks,
                short_blind_null_max_z=short["null_max_z"],
                transferred_tracks=transfers,
            )
        )
    return dict(
        id_band_center_hz=center,
        processing_rate_hz=mr.RATE,
        processing_width_hz=mr.SYNC_BW,
        full=dict(
            searchable=full["searchable"],
            integrated_frames=full["integrated_frames"],
            null_max_z=full.get("null_max_z"),
            tracks=[full_track(t) for t in full["tracks"]],
        ),
        quarters=quarters,
    )


def run(source):
    pairs, meta = read_science(source)
    native = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
    narrow = virtual_receiver(native, meta["center_hz"], mr.RATE, mr.SYNC_BW)
    return dict(
        schema="leo.research.continuous-id-comparison/v1",
        source=meta,
        **read_id_band(narrow, channel=channel_from_id_if(meta["center_hz"])),
    )


def references():
    reports = []
    for path, expected_sha in ((GOOD, GOOD_SHA), (STRONG, STRONG_SHA)):
        data = path.read_bytes()
        if sha(data) != expected_sha:
            raise ValueError("unrecognized native rooftop positive IQ")
        pairs = np.frombuffer(data, "<i2").reshape(-1, 2)
        reports.append(dict(path=str(path), iq_sha256=expected_sha, **read_id_band(pairs)))
    return reports


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path, nargs="?")
    p.add_argument("output", type=Path)
    p.add_argument(
        "--references", action="store_true", help="Run the two prior native 10 MS/s positives"
    )
    a = p.parse_args()
    if (a.source is None) != a.references:
        p.error("use a burst directory or --references")
    if a.output.exists() or a.output.resolve().is_relative_to("/mnt/qnap01"):
        p.error("a new writable evidence path outside the read-only QNAP is required")
    result = references() if a.references else run(a.source)
    with a.output.open("x") as f:
        json.dump(result, f, indent=2, allow_nan=False)
        f.write("\n")
