"""Read the channel's ID control band from native-rate rooftop IQ on the proven decoder grid."""

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from counter_campaign import plan

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
    str(HERE.parent / "2026_11_27_xyz_anchor"),
    str(HERE.parent / "2026_11_27_xyz_wide"),
]
from id_anchor import (  # noqa: E402
    RATE,
    blind_lane,
    capture_geometry,
    capture_receivers,
    is_id_visit,
    narrow_coverage,
)
from marker_replay import SYNC_BW, downconvert  # noqa: E402

ID_CENTERS = {channel: plan(channel, profiles=("id",))[0] for channel in range(1, 5)}


def projection_width(rate, width, readback_hz, channel):
    shift = ID_CENTERS[channel] - readback_hz
    if rate == RATE and width == SYNC_BW and abs(shift) <= 10:
        # Native ID capture on the original decoder grid, within tuner readback tolerance.
        return SYNC_BW
    if rate not in (15_000_000, 20_000_000, 25_000_000, 30_720_000) or not 0 < width <= rate:
        raise ValueError("invalid ID control capture geometry")
    usable = width - 2 * abs(shift)
    if usable >= SYNC_BW:
        return SYNC_BW
    if (rate, width) == (15_000_000, 12_000_000) and abs(shift + 9 * 234_375) <= 12:
        return usable
    raise ValueError("validated ID band falls outside the measured analog passband")


def project(pairs, rate, width, readback_hz, channel=2):
    """Translate only the measured symmetric overlap; sample zero keeps its origin."""
    shift = ID_CENTERS[channel] - readback_hz
    bandwidth = projection_width(rate, width, readback_hz, channel)
    if rate == RATE:
        return pairs
    values = pairs[:, 0].astype(np.float32) + 1j * pairs[:, 1].astype(np.float32)
    narrow = downconvert(values, rate, shift, bandwidth)
    # The detector converts pairs to float internally. Preserve fractional precision here.
    return np.column_stack((narrow.real, narrow.imag))


def decode(pairs, rate, width, readback_hz, rx, origin, channel=2):
    values = project(pairs, rate, width, readback_hz, channel)
    bandwidth = projection_width(rate, width, readback_hz, channel)
    options = {} if bandwidth == SYNC_BW else {"bandwidth": bandwidth}
    result = blind_lane(values, rx, 0, **options)
    for track in result["tracks"]:
        if rate == RATE and not narrow_coverage([track["cfo_hz"]], width):
            # Off-center physical controls cannot supply an independent native ID witness.
            track.update(
                decision=dict(number=None, status="insufficient measured ID/control band"),
                fits={},
            )
            track.pop("next_id_bit", None)
        for end in ("first", "last"):
            local = track[f"{end}_frame_sample"]
            track[f"{end}_native_sample"] = origin + local * rate / RATE
    return dict(receiver=rx, native_start_sample=origin, native_samples=len(pairs), **result)


def replay(path, digest, rate, width, readback_hz, receivers, channel=2):
    if len(receivers) not in (1, 2) or not set(receivers) <= {0, 1}:
        raise ValueError("invalid receiver lanes")
    if len(set(receivers)) != len(receivers):
        raise ValueError("duplicate receiver lane")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError(f"IQ digest mismatch in {path}")
    size = path.stat().st_size
    if not size or size % (4 * len(receivers)):
        raise ValueError(f"malformed interleaved CI16 in {path}")
    raw = np.memmap(path, mode="r", dtype="<i2").reshape(-1, len(receivers), 2)
    # Limit the constant-slope blind clock fit to the calibrated subsecond regime.
    # Fixed non-overlapping windows prevent duplication of observations.
    span = rate * 3 // 4
    windows = []
    for lo in range(0, len(raw), span):
        for lane, rx in enumerate(receivers):
            windows.append(
                decode(raw[lo : lo + span, lane], rate, width, readback_hz, rx, lo, channel)
            )
    return dict(
        path=str(path),
        raw_sha256=digest,
        source_rate_hz=rate,
        analog_width_hz=width,
        observed_if_hz=readback_hz,
        source_samples=len(raw),
        projection_rate_hz=RATE,
        projection_width_hz=projection_width(rate, width, readback_hz, channel),
        projected_if_hz=ID_CENTERS[channel],
        windows=windows,
    )


def visit(job):
    base, row, rate, width, receivers = job
    lower = row["first_sample_counter"]
    upper = row["last_sample_counter_exclusive"]
    receipt = row["receipt"]
    if (
        (lower, upper) != (receipt["valid_start"], receipt["valid_end"])
        or upper - lower != row["samples"]
        or (rate, width) != (receipt["source_rate_hz"], receipt["analog_bandwidth_hz"])
        or row["observed_if_hz"] != receipt["frequency_hz"]
        or receipt["iq_bytes"] != row["samples"] * len(receivers) * 4
        or (base / row["path"]).stat().st_size != receipt["iq_bytes"]
    ):
        raise ValueError(f"inconsistent native counter, tuning or geometry in {row['path']}")
    decoded = replay(
        base / row["path"],
        row["sha256"],
        rate,
        width,
        row["observed_if_hz"],
        receivers,
        row["channel"],
    )
    return {**row, "id_replay": decoded}


def session(directory, workers):
    receipt = (directory / "capture.jsonl").read_bytes()
    messages = [json.loads(line) for line in receipt.splitlines()]
    terminal = messages[-1]
    captures = [m for m in messages if m["event"] == "capture"]
    if (
        terminal["event"] != "terminal"
        or terminal["terminal"]["error"]
        or terminal["terminal"]["delivered"] != len(captures)
        or terminal["buffers"] != len(captures)
    ):
        raise ValueError("capture session is unsealed or incomplete")
    rate, width = capture_geometry(messages)
    receivers = capture_receivers(messages)
    selected = [row for row in captures if row["profile"] == "id"]
    if not all(
        is_id_visit(row, centers=ID_CENTERS)
        and row["receipt"]["session"] == terminal["terminal"]["session"]
        and row["receipt"]["generation"] == terminal["terminal"]["generation"]
        for row in selected
    ):
        raise ValueError("unexpected tuning or native session for an ID control")
    if len({r["sha256"] for r in selected}) != len(selected):
        raise ValueError("duplicate IQ hash within ID controls")
    if any(
        a["last_sample_counter_exclusive"] > b["first_sample_counter"]
        for a, b in zip(selected, selected[1:], strict=False)
    ):
        raise ValueError("overlapping native time ranges")
    with ThreadPoolExecutor(workers) as pool:
        visits = list(pool.map(visit, [(directory, r, rate, width, receivers) for r in selected]))
    return dict(
        capture_dir=str(directory),
        capture_jsonl_sha256=hashlib.sha256(receipt).hexdigest(),
        source_rate_hz=rate,
        analog_width_hz=width,
        receiver_lanes=receivers,
        visits=visits,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    result = session(a.directory, a.workers)
    a.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
