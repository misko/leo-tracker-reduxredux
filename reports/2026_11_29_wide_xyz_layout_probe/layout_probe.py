"""Read partial XYZ under each published directory layout without position priors."""

import argparse
import hashlib
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

from leo.analysis.starlink.interior_waveform import RATE, SPACING, convert, resource_phase

REPORTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(REPORTS / name)
    for name in (
        "2026_11_29_wide_xyz_decoder",
        "2026_11_27_xyz_wide",
    )
]
from marker_replay import AXES, DATA, HOLD, LENGTHS, TRAIN  # noqa: E402
from marker_replay import test_marker as check_marker  # noqa: E402
from recover_xyz import T, aperture, axis_model, complex_iq, read_raw  # noqa: E402

BASE = 228
MEASURED_EDGES = (-24_461_064, 25_220_252)
MEASURED_EDGES_50 = (-20_314_235, 19_219_122)
CONTROL_CELLS = (("wrong_symbol", 1, 0), ("minus_carrier", 0, -1), ("plus_carrier", 0, 1))
MIN_AXIS_BITS = 8
MIN_AXIS_PHASE = 0.75
MIN_SYMBOL_MARGIN = 0.15
_, SSS, _, PN = axis_model("X")
PHASES = resource_phase(DATA, PN)


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def bound_input(report):
    source = report["source"]
    path = Path(source["path"])
    first, count = source["start_sample"], source["samples"]
    if source["kind"] == "raw_le_ci16":
        raw, observed = read_raw(path, first, count)
        if observed["iq_window_sha256"] != source["iq_window_sha256"]:
            raise ValueError("raw IQ differs from frozen sync input")
        return raw
    if source["kind"] != "verified_sealed_le_ci16":
        raise ValueError("unsupported frozen sync source")
    receipt = source["verification"]
    if (
        not all(
            receipt[key] is True
            for key in (
                "verified",
                "sealed_before_download",
                "consecutive_hardware_counters",
                "no_observed_overrun",
            )
        )
        or digest((path / "capture.json").read_bytes()) != receipt["source_capture_sha256"]
        or len(receipt["iq_sha256"]) != 2
        or receipt["sample_rate_hz"] != report["sample_rate_hz"]
        or receipt["actual_if_hz"] != report["capture_center_hz"]
        or receipt["rf_bandwidth_hz"] != report["nominal_rf_bandwidth_hz"]
    ):
        raise ValueError("frozen verification receipt differs from acquisition")
    refills = []
    for index, expected in enumerate(receipt["iq_sha256"]):
        payload = (path / f"frame-{index:04d}.ci16").read_bytes()
        if digest(payload) != expected:
            raise ValueError("stored refill differs from frozen verification receipt")
        refills.append(payload)
    window = b"".join(refills)[4 * first : 4 * (first + count)]
    if len(window) != 4 * count or digest(window) != source["iq_window_sha256"]:
        raise ValueError("expected window differs from frozen sync input")
    return complex_iq(window)


def products(iq, start, cfo, center):
    """Same FFT, reference transfer and physical resource rotation as marker_evidence."""
    rotation = np.exp(2j * np.pi * (center * SPACING * T[:, :1] - cfo * T) / RATE)
    fraction = np.exp(2j * np.pi * (center - math.floor(center)) * np.arange(256) / 256)
    grid = np.fft.fft(iq[start + T] * rotation * fraction)[:, (DATA - math.floor(center)) % 256]
    return grid[1:] * (grid[0].conj() * SSS[DATA % 1024] / PHASES)


def phase_score(values):
    return float(np.mean(np.real(values**2))) if values.size else None


def raw_axis(values, visible):
    signs = (values.real < 0) & visible
    return {
        "read_bits": int(visible.sum()),
        "mask": f"{pack_u64(visible):016x}",
        "raw_word": f"{pack_u64(signs):016x}",
        "phase_projection": phase_score(values[visible]),
    }


def pack_u64(bits):
    return int.from_bytes(np.packbits(bits, bitorder="little").tobytes(), "little")


def marker_report(observed, available, layout, shift=0):
    result = check_marker(observed, available, PN, layout, shift)
    if result is None:
        return {
            "status": "out_of_band",
            "early_bits": int(available[BASE + 8 * layout + shift + TRAIN].sum()),
            "late_bits": int(available[BASE + 8 * layout + shift + HOLD].sum()),
        }, None
    match = (
        result["held_errors"] == 0
        and result["training_coherence"] >= 0.75
        and result["holdout_mean_projection"] >= 0.65
    )
    measured = result.get("measured")
    status = "marker_gate_passed" if measured is not None else "marker_failed"
    if measured is None and match:
        status = "marker_only"
    summary = {
        "status": status,
        "mode": result["marker"],
        "training_coherence": result["training_coherence"],
        "held_errors": result["held_errors"],
        "held_bits": len(HOLD) if result["marker"] == "full_marker" else len(HOLD) - 5,
        "held_projection": result["holdout_mean_projection"],
        "independent_bpsk_carriers": result["independent_bpsk_carriers"],
        "independent_bpsk_concentration": result["after_training_bpsk_concentration"],
    }
    for key in ("id_mask", "id_value", "id_low15"):
        if key in result:
            summary[key] = result[key]
    return summary, measured


def coordinate_phasors(unit, length):
    """Descramble each axis using the winding verified on the public reference."""
    scramble = 1 - 2 * PN[(21465 + ((8 * length + AXES) ^ 7)) % 32767].astype(int)
    return -unit[:, BASE + length * 8 + AXES] * scramble


def evaluate_frame(values, available):
    """Rank no layouts. Return physical bits and independent checks for each one."""
    unit = values / np.maximum(abs(values), 1e-20)
    possibilities = []
    for length in LENGTHS:
        offset = BASE + length * 8
        indices = offset + AXES
        covered = available[indices]
        if not covered.any():
            continue
        # The raw winding is fixed from the independent public reference. Marker
        # phase and polarity are fitted separately and never change the raw words.
        raw = coordinate_phasors(unit, length)
        target, marker_words = marker_report(values[0], available, length)
        controls = {
            name: marker_report(values[symbol], available, length, shift)[0]
            for name, symbol, shift in CONTROL_CELLS
        }
        axes = {}
        for label, nominal, wrong, visible in zip("XYZ", *raw, covered, strict=True):
            entry = raw_axis(nominal, visible)
            wrong_phase = phase_score(wrong[visible])
            target_phase = entry["phase_projection"]
            quality = (
                entry["read_bits"] >= MIN_AXIS_BITS
                and target_phase >= MIN_AXIS_PHASE
                and target_phase - wrong_phase >= MIN_SYMBOL_MARGIN
            )
            entry.update(
                wrong_symbol_phase_projection=wrong_phase,
                conditional_axis_quality=quality,
                marker_phased_word=marker_words[label]["word"] if marker_words else None,
            )
            axes[label] = entry
        marker_controls_failed = all(
            control["status"] == "marker_failed" for control in controls.values()
        )
        possibilities.append(
            {
                "directory_bytes": length,
                "layout_supported": marker_words is not None and marker_controls_failed,
                "marker": target,
                "marker_controls": controls,
                "axes": axes,
            }
        )
    if sum(v["layout_supported"] for v in possibilities) > 1:
        for row in possibilities:
            row["layout_ambiguous"] = row["layout_supported"]
            row["layout_supported"] = False
    return possibilities


def decode(sync_file):
    sync_bytes = sync_file.read_bytes()
    synced = json.loads(sync_bytes)
    rate = synced["sample_rate_hz"]
    edges = synced["usable_offsets_hz"]
    # The rooftop 60 MS/s calibration is conditional on this release/IF/profile.
    verification = synced["source"].get("verification", {})
    if verification.get("fixed_if_qualification") and (
        abs(synced["capture_center_hz"] - 1_342_343_750) <= 10
    ):
        setting = rate, synced["nominal_rf_bandwidth_hz"]
        edges = {(RATE, 56e6): MEASURED_EDGES, (50e6, 50e6): MEASURED_EDGES_50}.get(setting, edges)
    arc = aperture(
        rate,
        synced["capture_center_hz"],
        synced["carrier_hz"],
        synced["nominal_rf_bandwidth_hz"],
        *edges,
    )
    if arc.shift != synced["digital_center_shift_hz"] or synced["processing_rate_hz"] != RATE:
        raise ValueError("unrecognized processing grid in frozen acquisition")
    raw = bound_input(synced)
    iq = raw if rate == RATE and not arc.shift else convert(raw, rate, arc.shift, min(rate, RATE))
    first = synced["source"]["start_sample"]
    candidates = []
    for frozen in synced["candidates"]:
        cfo, native = frozen["cfo_hz"], frozen["sample_index"]
        sample = round((frozen["sample_time_s"] - first / rate) * RATE)
        row = {"sample_index": native, "cfo_hz": cfo, "sync": frozen["sync"]}
        if "hardware_sample_counter" in frozen:
            row["hardware_sample_counter"] = frozen["hardware_sample_counter"]
        if frozen["status"] == "payload_outside_iq" or sample < 0 or sample + T.max() >= len(iq):
            row.update(status="payload_outside_iq", layouts=[])
        else:
            decoded = evaluate_frame(
                products(iq, sample, cfo, arc.center_bin), arc.covered(DATA, cfo)
            )
            row.update(status="evaluated", layouts=decoded)
        candidates.append(row)
    return {
        "schema": "leo.research.wide-xyz-layout-probe/v1",
        "source": synced["source"]["path"],
        "frozen_sync_sha256": digest(sync_bytes),
        "probe_sha256": digest(Path(__file__).read_bytes()),
        "usable_offsets_hz": list(edges),
        "sample_rate_hz": rate,
        "candidate_counts": dict(Counter(row["status"] for row in candidates)),
        "supported_layouts": dict(
            Counter(
                layout["directory_bytes"]
                for row in candidates
                for layout in row["layouts"]
                if layout["layout_supported"]
            )
        ),
        "candidates": candidates,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Frozen decoder JSON or directory of burst JSON")
    parser.add_argument("output", type=Path, help="New JSON file or output directory")
    parser.add_argument("--follow-count", type=int, help="Watch for this number of decoded bursts")
    args = parser.parse_args()
    if args.output.resolve().is_relative_to("/mnt/qnap01"):
        parser.error("output must be outside the read-only QNAP")
    if args.source.is_dir():
        args.output.mkdir(parents=True, exist_ok=True)
        follow(args.source, args.output, args.follow_count)
    else:
        with args.output.open("x") as out:
            out.write(encode(decode(args.source)))


def encode(result):
    return json.dumps(result, allow_nan=False, separators=(",", ":")) + "\n"


def follow(source, output, expected):
    if output.resolve() == source.resolve():
        raise ValueError("layout probe output must be separate from frozen sync inputs")
    probe = digest(Path(__file__).read_bytes())
    handled = set()
    while True:
        inputs = sorted(path for path in source.glob("burst-*.json") if path.name not in handled)
        for path in inputs:
            target = output / path.name
            if target.exists():
                old = json.loads(target.read_text())
                if old.get("probe_sha256") == probe and old["frozen_sync_sha256"] == digest(
                    path.read_bytes()
                ):
                    handled.add(path.name)
                    continue
            try:
                result = decode(path)
            except json.JSONDecodeError:
                if expected is None:
                    raise
                continue
            staged = target.with_name(f".{target.name}.tmp")
            staged.write_text(encode(result))
            staged.replace(target)
            handled.add(path.name)
        if expected is None or len(handled) >= expected:
            break
        time.sleep(4)


if __name__ == "__main__":
    main()
