"""Apply the existing independent Code 5 gates to a single, bounded ID dwell."""

import argparse
import hashlib
import importlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np

RF = Path(__file__).resolve().parents[1] / "2026_11_27_multitrack_code5" / "rf"
sys.path.insert(0, str(RF))

dr = importlib.import_module("deep_relay")
rs = importlib.import_module("replay_seeds")
extension = importlib.import_module("number_extension")

PERIOD = rs.PERIOD
RATE = rs.RATE
ID_CENTERS = {2: 1_308_476_562, 4: 1_808_476_562, 5: 1_208_476_562, 7: 1_708_476_562}
ID_TUNING_TOLERANCE_HZ = 10


@lru_cache(maxsize=8)
def prepare(bandwidth=rs.WIDTH):
    sss = rs.sss_vector()
    native = [row[:: rs.nd.RATE // RATE] for row in rs.nd.sync_templates(sss, rs.CENTER, bandwidth)]
    banks = [
        [
            np.ascontiguousarray(
                row * np.exp(2j * np.pi * f * np.arange(len(row)) / RATE) / np.linalg.norm(row),
                dtype=np.complex64,
            )
            for row in native
        ]
        for f in rs.CFO
    ]
    return sss, native, banks


def narrow_coverage(cfo, bandwidth):
    # Include the full per-epoch +/-75 kHz refinement and the +/-2-bin controls.
    bins = rs.nd.DATA[228 + 8 * 24 - 2 : 228 + 8 * 24 + 26 + 2]
    edges = (bins[[0, -1]] - rs.CENTER) * 234_375
    return (
        edges[0] + min(cfo) - 75_000 >= -bandwidth / 2
        and edges[1] + max(cfo) + 75_000 <= bandwidth / 2
    )


def frame_report(raw, times, cfo, bandwidth=rs.WIDTH, *, frame_order=None):
    if bandwidth < rs.WIDTH and not narrow_coverage(cfo, bandwidth):
        return dict(
            decision=dict(number=None, status="insufficient measured ID/control band"), fits={}
        )
    sss, _, _ = prepare()
    signal, wrong, quality = rs.pool.extract(raw, times, cfo, sss, bandwidth=bandwidth)
    off, _, _ = rs.pool.extract(raw, times + 3200, cfo, sss, bandwidth=bandwidth)
    null, _, _ = rs.pool.extract(raw, times, cfo, sss, phase_null=True, bandwidth=bandwidth)
    # Keep extraction and phase-scramble controls attached to the physical frames.
    # The pooled readers split their supplied rows at len(rows) // 2.
    first_group_size = None
    if frame_order is not None:
        if not np.array_equal(np.sort(frame_order), np.arange(len(times))):
            raise ValueError("Expected a permutation of all extracted ID frames")
        signal, wrong, quality, off, null, cfo = (
            values[frame_order] for values in (signal, wrong, quality, off, null, cfo)
        )
        first_group_size = len(times) // 2
    report = rs.scan_decode.full_fit(signal, quality, wrong, off, null)
    number = report["decision"]["number"]
    if number is not None:
        report["next_id_bit"] = {
            name: next_id_bit(value, quality, cfo, number, first_group_size=first_group_size)
            for name, value in (("first_slot", signal), ("next_slot", wrong), ("off_clock", off))
        }
    return report


def next_id_bit(values, quality, cfo, number, *, first_group_size=None):
    estimates = extension.read_extra(
        values, cfo, quality, number, first_group_size=first_group_size
    )
    halves = [half[0] for half in estimates]
    observed = set()
    if all(half is not None and half["epochs"] >= 8 for half in halves):
        observed = {half[k] for half in halves for k in ("bit", "sync_weighted_bit")}
    bit = observed.pop() if len(observed) == 1 else None
    return dict(
        bit26=bit,
        contiguous_low16=None if bit is None else number + (bit << 15),
        halves=halves,
    )


def blind(raw, seed=8475, bandwidth=rs.WIDTH):
    _, native, banks = prepare(bandwidth)
    profiles = dr.chunk_profiles(raw, 0, len(raw), banks)
    if len(profiles) < 4:
        return dict(searchable=False, integrated_frames=len(profiles) * dr.CHUNK_FRAMES, tracks=[])
    hits, null = dr.detections(profiles, seed)
    tracks = []
    for phase, slope, score in hits:
        period = PERIOD * (1 + dr.SLOPES[slope])
        times = (phase + 0.5) * dr.PHASE_STEP + np.arange(len(profiles) * dr.CHUNK_FRAMES) * period
        times = times[(times > 100) & (times < len(raw) - 3500)]
        times, cfo, sync = dr.refine_sync(raw, times, native)
        tracks.append(
            dict(
                frames=len(times),
                score=score,
                cfo_hz=float(cfo[0]),
                slope_ppm=float(dr.SLOPES[slope] * 1e6),
                first_frame_sample=float(times[0]),
                last_frame_sample=float(times[-1]),
                sync_mean_pss_sss=sync,
                **frame_report(raw, times, cfo, bandwidth),
            )
        )
    return dict(
        searchable=True,
        integrated_frames=len(profiles) * dr.CHUNK_FRAMES,
        null_max_z=null,
        tracks=tracks,
    )


def recenter_iq(raw, center_hz):
    """Translate a receiver lane in memory while preserving its sample indices."""
    if not center_hz:
        return raw
    if abs(center_hz) >= RATE // 2:
        raise ValueError("digital CFO center must lie inside the native Nyquist interval")
    values = raw[:, 0].astype(np.float32) + 1j * raw[:, 1].astype(np.float32)
    phase = -2j * np.pi * center_hz / RATE * np.arange(len(values))
    values *= np.exp(phase).astype(np.complex64)
    pairs = np.rint(np.column_stack((values.real, values.imag)))
    limit = np.iinfo(np.int16)
    return np.clip(pairs, limit.min, limit.max).astype("<i2")


def blind_lane(raw, receiver, center_hz, *, bandwidth=rs.WIDTH):
    options = {} if bandwidth == rs.WIDTH else {"bandwidth": bandwidth}
    result = blind(recenter_iq(raw, center_hz), seed=8475 + receiver, **options)
    if center_hz:
        result["digital_cfo_center_hz"] = center_hz
        for track in result["tracks"]:
            track["residual_cfo_hz"] = track["cfo_hz"]
            track["cfo_hz"] += center_hz
    return result


def is_id_visit(row, centers=ID_CENTERS):
    if row["event"] != "capture":
        return False
    nominal = centers.get(row["channel"])
    if nominal is None:
        return False
    requested = row["requested_if_hz"]
    if abs(requested - nominal) <= ID_TUNING_TOLERANCE_HZ:
        return True
    offset = row.get("tuning_offset_hz")
    declared = row.get("nominal_if_hz")
    observed = row.get("observed_if_hz")
    return (
        row.get("profile") == "id"
        and offset is not None
        and declared is not None
        and observed is not None
        and abs(declared - nominal) <= ID_TUNING_TOLERANCE_HZ
        and abs(requested - declared - offset) <= ID_TUNING_TOLERANCE_HZ
        and abs(observed - requested) <= ID_TUNING_TOLERANCE_HZ
    )


def live_visit(args):
    directory, row, centers_hz, declared_receivers = args
    path = directory / row["path"]
    n = row["samples"]
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if row["sha256"] != digest or path.stat().st_size not in (n * 4, n * 8):
        raise ValueError(f"unexpected IQ digest or geometry in {path}")
    raw = np.memmap(path, mode="r", dtype="<i2").reshape(n, -1, 2)
    receivers = declared_receivers if declared_receivers is not None else tuple(range(raw.shape[1]))
    if len(receivers) != raw.shape[1]:
        raise ValueError(f"receiver metadata disagrees with IQ geometry in {path}")
    channels = [
        dict(searchable=False, integrated_frames=0, tracks=[]) for _ in range(max(receivers) + 1)
    ]
    for column, receiver in enumerate(receivers):
        channels[receiver] = blind_lane(raw[:, column], receiver, centers_hz[receiver])
    return {**row, "receivers": channels}


def capture_receivers(rows):
    for row in rows:
        if row["event"] == "configured" and "channels" in row["settings"]:
            receivers = tuple(row["settings"]["channels"])
        elif row["event"] == "setup" and "rx_mask" in row["setup"]:
            receivers = tuple(i for i in range(2) if row["setup"]["rx_mask"] & (1 << i))
        else:
            continue
        if receivers not in ((0,), (1,), (0, 1), (1, 0)):
            raise ValueError("capture receiver metadata is invalid")
        return receivers
    return None


def live(directory, workers, max_files, centers_hz=(0, 0)):
    rows = [json.loads(line) for line in (directory / "capture.jsonl").read_text().splitlines()]
    geometry = capture_geometry(rows)
    if geometry != (RATE, rs.WIDTH):
        raise ValueError("Expected a native 10 MS/s, 8 MHz capture")
    selected = [row for row in rows if is_id_visit(row)]
    receivers = capture_receivers(rows)
    with ThreadPoolExecutor(workers) as pool:
        results = list(
            pool.map(
                live_visit, [(directory, r, centers_hz, receivers) for r in selected[:max_files]]
            )
        )
    return dict(capture=str(directory), windows=results)


def capture_geometry(rows):
    for row in rows:
        if row["event"] == "configured":
            settings = row["settings"]
            return settings["sample_rate_hz"], settings["bandwidth_hz"]
        if row["event"] == "setup":
            settings = row["setup"]
            return settings["source_rate_hz"], settings["analog_bandwidth_hz"]
    raise ValueError("Capture receipt has no attested geometry")


def calibration_visit(job):
    path, cache, expected = job
    raw = np.memmap(path, mode="r", dtype="<i2").reshape(-1, 2)
    with np.load(cache) as archive:
        times, cfo = archive["time"], archive["cfo"]
    results = []
    # The start is held fixed for the sweep. The frozen timing/CFO branch
    # measures payload sensitivity separately from blind acquisition.
    lo = max(0, int(times[0]) - 120)
    for length in (50, 100, 200, 350, 500, 740):
        hi = min(lo + length * (RATE // 1000), len(raw))
        keep = (times > lo + 100) & (times < hi - 3500)
        region = raw[lo:hi]
        frozen = frame_report(region, times[keep] - lo, cfo[keep])["decision"]
        fresh = blind(region)
        results.append(
            dict(
                length_ms=length,
                start_sample=lo,
                frozen_frames=int(keep.sum()),
                frozen=frozen,
                new_sync_tracks=len(fresh["tracks"]),
                blind=[row["decision"] for row in fresh["tracks"]],
            )
        )
    return dict(cache=str(cache), expected=expected, results=results)


def calibrate(workers):
    name = "historical-a-ch2-id10"
    row = next(r for r in rs.corpus() if r["capture"] == name)
    source = Path(row["iq"])
    deep = rs.ROOT / "deep-relay"
    choices = []
    for mode in ("A-control", "A-remaining"):
        receipt = json.loads((deep / f"{name}-{mode}.json").read_bytes())
        if receipt["iq_sha256"] != row["sha256"]:
            raise ValueError("archived receipt does not bind the IQ")
        for track in receipt["tracks"]:
            n = track["decision"]["number"]
            if n is not None:
                choices.append((float(track["first_epoch_s"]), n, Path(track["epoch_cache"])))
    selected = sorted(choices)[::3]
    with source.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != row["sha256"]:
        raise ValueError("IQ hash does not match archived evidence")
    with ThreadPoolExecutor(workers) as pool:
        results = list(
            pool.map(calibration_visit, [(source, cache, n) for _, n, cache in selected])
        )
    summary = []
    for length in (50, 100, 200, 350, 500, 740):
        pairs = [
            (t["expected"], r) for t in results for r in t["results"] if r["length_ms"] == length
        ]
        summary.append(
            dict(
                length_ms=length,
                total=len(pairs),
                frozen_matches=sum(r["frozen"]["number"] == n for n, r in pairs),
                blind_matches=sum(any(b["number"] == n for b in r["blind"]) for n, r in pairs),
                blind_other=sum(
                    any(b["number"] not in (n, None) for b in r["blind"]) for n, r in pairs
                ),
            )
        )
    return dict(source=str(source), iq_sha256=digest, summary=summary, visits=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--calibrate", action="store_true")
    modes.add_argument("--capture", type=Path)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--max-files", type=int)
    parser.add_argument(
        "--rx0-cfo-center-hz", type=int, default=0, help="frequency to subtract from RX0 IQ"
    )
    parser.add_argument(
        "--rx1-cfo-center-hz", type=int, default=0, help="frequency to subtract from RX1 IQ"
    )
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = (
        calibrate(args.workers)
        if args.calibrate
        else live(
            args.capture,
            args.workers,
            args.max_files,
            (args.rx0_cfo_center_hz, args.rx1_cfo_center_hz),
        )
    )
    args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
