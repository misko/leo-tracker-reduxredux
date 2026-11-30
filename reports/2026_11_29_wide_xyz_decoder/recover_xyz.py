"""Recover conditional same-frame XYZ from fixed-frequency LE CI16 or sealed v0.65 IQ."""

import argparse
import hashlib
import json
import math
import os
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import signal

from leo.analysis.starlink.interior_waveform import RATE, SLOT, SPACING, convert, resource_phase

REPORTS = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(REPORTS / name) for name in ("2026_11_29_v065_rooftop", "2026_11_29_v065_fixed_xyz")
]
from burst_replay import T, axis_model, field, field_model, sync_templates  # noqa: E402
from independent_sync import REFINED_MIN_EACH, REFINED_MIN_SUM, refine  # noqa: E402, F401
from marker_replay import DATA, HOLD, TRAIN, test_marker  # noqa: E402

DIRECT_STEP_HZ = 100_000
DEFAULT_CFO_HZ = 1_200_000
DIRECTORY_BYTES = 24
RECORD_ORDINAL = 228
RECORD_BASE = RECORD_ORDINAL + 8 * DIRECTORY_BYTES
XYZ_BINS = DATA[RECORD_BASE + 60 : RECORD_BASE + 252]
BAND_CENTER_HZ = 74 * SPACING
EDGE_GUARD_HZ = 400_000
DIRECT_DISTANCE = 64
COARSE_MIN_EACH = 0.20
COARSE_MIN_SUM = 0.58
SIGNIFICANT_LSB = 38
AXIS_SCORE_MIN = 0.75
CONTROL_MARGIN_MIN = 0.15
ORBIT_RADIUS_RANGE_M = (6_300_000, 8_500_000)
FRAME_BLOCK_S = 0.050


def sha256(payload):
    return hashlib.sha256(payload).hexdigest()


def complex_iq(payload):
    pairs = np.frombuffer(payload, dtype="<i2").reshape(-1, 2)
    return pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")


def read_raw(path, first, count):
    with path.open("rb") as src:
        before = os.fstat(src.fileno())
        total, remainder = divmod(before.st_size, 4)
        if remainder or first < 0 or first >= total:
            raise ValueError("raw source must contain complete LE CI16 samples and a valid start")
        count = total - first if count is None else count
        if count <= 0 or first + count > total:
            raise ValueError("requested sample window lies outside the source")
        src.seek(first * 4)
        payload = src.read(count * 4)
        if len(payload) != count * 4 or os.fstat(src.fileno()).st_mtime_ns != before.st_mtime_ns:
            raise ValueError("raw source changed while reading")
    return complex_iq(payload), {
        "kind": "raw_le_ci16",
        "path": str(path),
        "file_samples": total,
        "start_sample": first,
        "samples": count,
        "iq_window_sha256": sha256(payload),
    }


def read_sealed(path, verifier, first, count):
    verification = subprocess.run(
        [sys.executable, str(verifier), str(path)],
        check=True,
        capture_output=True,
    )
    receipt = json.loads(verification.stdout)
    if (
        receipt["schema"]
        not in ("spf.fixed-highrate-verification/v1", "spf.centered-reference-verification/v1")
        or not all(
            receipt[k] is True
            for k in (
                "verified",
                "sealed_before_download",
                "consecutive_hardware_counters",
                "no_observed_overrun",
            )
        )
        or receipt["frames"] != len(receipt["iq_sha256"])
        or receipt["frames"] != 2
    ):
        raise ValueError("verifier did not attest a complete, contiguous sealed capture")
    manifest = (path / "capture.json").read_bytes()
    if sha256(manifest) != receipt["source_capture_sha256"]:
        raise ValueError("native manifest differs from the verified manifest")

    total = receipt["samples_per_rx"]
    if (
        type(total) is not int
        or total <= 0
        or total % 2
        or receipt["iq_bytes"] != total * 4
        or receipt["end_sample_sequence"] - receipt["first_sample_sequence"] != total
    ):
        raise ValueError("receipt has inconsistent native sample counts")
    refills = []
    for index, expected in enumerate(receipt["iq_sha256"]):
        payload = (path / f"frame-{index:04d}.ci16").read_bytes()
        if len(payload) != total * 2 or sha256(payload) != expected:
            raise ValueError(f"refill {index} differs from the verified IQ")
        refills.append(payload)
    count = total - first if count is None else count
    if first < 0 or count <= 0 or first + count > total:
        raise ValueError("requested sample window lies outside the sealed capture")
    payload = b"".join(refills)[4 * first : 4 * (first + count)]
    return complex_iq(payload), {
        "kind": "verified_sealed_le_ci16",
        "path": str(path),
        "file_samples": total,
        "start_sample": first,
        "samples": count,
        "iq_window_sha256": sha256(payload),
        "verification_receipt_sha256": sha256(verification.stdout),
        "verifier": str(verifier),
        "verification": receipt,
    }


@dataclass(frozen=True)
class Aperture:
    sample_rate: int
    capture_center: float
    carrier: float
    bandwidth: float
    low: float
    high: float
    provenance: str

    @property
    def shift(self):
        # Above 60 MS/s, move toward the XYZ midpoint without wrapping native Nyquist.
        available = max(0.0, (self.sample_rate - RATE) / 2)
        offset = self.carrier + BAND_CENTER_HZ - self.capture_center
        return float(np.clip(offset, -available, available))

    @property
    def center_bin(self):
        return (self.capture_center + self.shift - self.carrier) / SPACING - 0.5

    @property
    def width(self):
        return min(self.sample_rate, RATE, self.bandwidth)

    @property
    def bounds(self):
        return max(self.low - self.shift, -RATE / 2), min(self.high - self.shift, RATE / 2)

    def covered(self, bins, cfo, *, reserve=0):
        low, high = self.bounds
        offsets = (bins - self.center_bin) * SPACING + cfo
        edge = EDGE_GUARD_HZ + SPACING / 2 + reserve
        return (offsets >= low + edge) & (offsets <= high - edge)


def aperture(rate, center, carrier, bandwidth, low, high):
    if rate < 50_000_000:
        raise ValueError("XYZ decoding requires at least 50 MS/s complex IQ")
    if not np.isfinite([center, carrier, bandwidth]).all() or bandwidth <= 0:
        raise ValueError("frequencies must be finite and bandwidth must be positive")
    if (low is None) != (high is None):
        raise ValueError("supply both measured usable offsets")
    if low is None:
        limit = min(rate, bandwidth) / 2
        low, high = -limit, limit
        provenance = "nominal_width_only"
    else:
        if not -rate / 2 <= low < high <= rate / 2:
            raise ValueError("usable source offsets must be ordered and inside native Nyquist")
        provenance = "caller_supplied_usable_edges"
    return Aperture(rate, center, carrier, bandwidth, low, high, provenance)


def acquisition(iq, templates, max_cfo, *, diagnostics=None, core=None, sample_offset=0):
    """Acquire each actual PSS/SSS pair at known spacing and check a wrong-lag control."""
    length = len(templates[0])
    lags = (SLOT, SLOT + 100)
    if len(iq) <= lags[-1] + length + 1:
        return [], []
    templates = [t / np.linalg.norm(t) for t in templates]
    n = np.arange(length)
    energy = np.r_[0, np.cumsum(abs(iq) ** 2, dtype=np.float64)]
    norms = np.sqrt(np.maximum(energy[length:] - energy[:-length], 1e-12)).astype("float32")
    scores = [np.zeros(len(norms) - lag, dtype="float32") for lag in lags]
    carriers = [np.zeros(len(row), dtype="int32") for row in scores]
    grid = sorted({*range(-max_cfo, max_cfo + 1, DIRECT_STEP_HZ), 0, max_cfo})
    for cfo in grid:
        rotation = np.exp(-2j * np.pi * cfo / RATE * n).astype("complex64")
        pss, sss = [
            abs(signal.oaconvolve(iq, (t.conj() * rotation)[::-1], mode="valid")) / norms
            for t in templates
        ]
        for arm, lag, best, frequency in zip(
            ("target", "wrong_lag"), lags, scores, carriers, strict=True
        ):
            p, s = pss[:-lag], sss[lag:]
            score = p + s
            if diagnostics is not None:
                # Own each physical start once, even where the FFT blocks overlap.
                lo, hi = core if core is not None else (0, len(score))
                lo, hi = max(0, lo), min(len(score), hi)
                if lo < hi:
                    i = lo + int(np.argmax(score[lo:hi]))
                    prior = diagnostics[arm]["best_coarse"]
                    if prior is None or score[i] > prior["sum"]:
                        diagnostics[arm]["best_coarse"] = dict(
                            sample_index=i + sample_offset,
                            cfo_hz=int(cfo),
                            pss=float(p[i]),
                            sss=float(s[i]),
                            sum=float(score[i]),
                        )
            keep = (
                (np.minimum(p, s) >= COARSE_MIN_EACH) & (score >= COARSE_MIN_SUM) & (score > best)
            )
            best[keep] = score[keep]
            frequency[keep] = cfo

    found = []
    for arm, lag, score, frequency in zip(
        ("target", "wrong_lag"), lags, scores, carriers, strict=True
    ):
        peaks, _ = signal.find_peaks(score, height=COARSE_MIN_SUM, distance=DIRECT_DISTANCE)
        if diagnostics is not None:
            lo, hi = core if core is not None else (0, len(score))
            diagnostics[arm]["coarse_peaks"] += int(np.count_nonzero((lo <= peaks) & (peaks < hi)))
        detections = {}
        for seed in peaks:
            row = refine(iq, templates, int(seed), int(frequency[seed]), lag)
            if row is None or abs(row["cfo_hz"]) > max_cfo:
                continue
            tick = row["sample_index"]
            current = detections.get(tick)
            if current is None or sum(current["sync"]) < sum(row["sync"]):
                detections[tick] = row
        found.append([detections[tick] for tick in sorted(detections)])
    return tuple(found)


def marker_evidence(iq, start, cfo, arc, sss, pn, phases):
    """Use only documented marker bits to train phase and check held-out known signs."""
    c = arc.center_bin
    rotation = np.exp(2j * np.pi * (c * SPACING * T[:, :1] - cfo * T) / RATE)
    fraction = np.exp(2j * np.pi * (c - math.floor(c)) * np.arange(256) / 256)
    spectra = np.fft.fft(iq[start + T] * rotation * fraction)[:, (DATA - math.floor(c)) % 256]
    products = spectra[1:] * (spectra[0].conj() * sss[DATA % 1024] / phases)
    available = arc.covered(DATA, cfo)
    results = {}
    for name, symbol, shift in (("target", 0, 0), ("wrong_symbol", 1, 0), ("next_carrier", 0, 1)):
        replay = test_marker(products[symbol], available, pn, DIRECTORY_BYTES, shift)
        if replay is None:
            results[name] = {"status": "marker_out_of_band"}
            continue
        outcome = (
            replay["held_errors"] == 0
            and replay["training_coherence"] >= 0.75
            and replay["holdout_mean_projection"] >= 0.65
        )
        status = "marker_match_only" if outcome else "marker_failed"
        if "measured" in replay:
            status = "full_marker_gate"
        results[name] = {
            k: v
            for k, v in replay.items()
            if k not in ("measured", "id_low15", "id_mask", "id_value")
        }
        results[name].update(
            status=status,
            held_bits=len(HOLD) if replay["marker"] == "full_marker" else len(HOLD) - 5,
        )
    results["available_early_marker_bits"] = int(available[RECORD_BASE + TRAIN].sum())
    results["available_late_marker_bits"] = int(available[RECORD_BASE + HOLD].sum())
    return results


def axis_phase(values):
    """Unit-sign squared phase projected on the predeclared real BPSK axis."""
    scores = []
    for row in values:
        present = row[np.isfinite(row)]
        scores.append(float(np.mean(np.real(present**2))) if len(present) else None)
    return scores


def words(values):
    axes = {}
    for axis, row in zip("XYZ", values, strict=True):
        present = np.isfinite(row)
        raw = np.packbits((row.real < 0) & present, bitorder="little").tobytes()
        mask = np.packbits(present, bitorder="little").tobytes()
        prefix = (
            (int.from_bytes(raw, "little") >> SIGNIFICANT_LSB)
            if present[SIGNIFICANT_LSB:].all()
            else None
        )
        axes[axis] = {
            "read_bits": int(present.sum()),
            "read_mask_u64_hex": f"{int.from_bytes(mask, 'little'):016x}",
            "raw_word_le_hex": raw.hex() if present.all() else None,
            "significant_prefix_u26_hex": f"{prefix:07x}" if prefix is not None else None,
        }
    packed = (
        b"".join(bytes.fromhex(a["raw_word_le_hex"]) for a in axes.values())
        if all(a["raw_word_le_hex"] for a in axes.values())
        else None
    )
    return axes, packed


def orbital_radius(payload):
    if payload is None:
        return None
    radius = math.hypot(*struct.unpack("<3d", payload))
    return radius if math.isfinite(radius) else None


def plausible_radius(radius):
    return radius is not None and ORBIT_RADIUS_RANGE_M[0] <= radius <= ORBIT_RADIUS_RANGE_M[1]


def qualify(row, values, marker):
    axes, packed = words(values[0])
    row["xyz_axes"] = axes
    row["payload_hex"] = packed.hex() if packed is not None else None
    _, shifted_symbol = words(values[1])
    _, shifted_carrier = words(values[2])
    row["next_symbol_hex"] = shifted_symbol.hex() if shifted_symbol is not None else None
    row["next_carrier_hex"] = shifted_carrier.hex() if shifted_carrier is not None else None
    row["marker"] = marker
    row["position_ecef_m"] = None
    if packed is None:
        row["status"] = "insufficient_xyz_bandwidth"
        return

    radius = orbital_radius(packed)
    row["raw_geocentric_radius_m"] = radius
    target_phase = axis_phase(values[0])
    controls = {}
    variants = (
        ("wrong_symbol", values[1], shifted_symbol),
        ("next_carrier", values[2], shifted_carrier),
    )
    for name, control, payload in variants:
        common = np.isfinite(values[0]) & np.isfinite(control)
        target, misplaced = (
            axis_phase(np.where(common, variant, np.nan)) for variant in (values[0], control)
        )
        counts = common.sum(axis=1).tolist()
        controls[name] = {
            "common_bits_by_axis": counts,
            "phase_projection_by_axis": misplaced,
            "geocentric_radius_m": orbital_radius(payload),
            "target_advantage_by_axis": [
                a - b if a is not None and b is not None else None
                for a, b in zip(target, misplaced, strict=True)
            ],
        }
    row["quality"] = {"phase_projection_by_axis": target_phase, "controls": controls}
    wrong_symbol = controls["wrong_symbol"]
    if min(target_phase) < AXIS_SCORE_MIN:
        row["status"] = "payload_phase_failed"
    elif (
        min(wrong_symbol["common_bits_by_axis"]) < 60
        or min(wrong_symbol["target_advantage_by_axis"]) < CONTROL_MARGIN_MIN
        or shifted_carrier is None
        or plausible_radius(controls["next_carrier"]["geocentric_radius_m"])
    ):
        row["status"] = "payload_control_failed"
    elif not plausible_radius(radius):
        row["status"] = "orbital_radius_failed"
    elif marker["target"]["status"] == "marker_failed":
        row["status"] = "known_marker_failed"
    elif any(
        marker[key]["status"] in ("full_marker_gate", "marker_match_only")
        for key in ("wrong_symbol", "next_carrier")
    ):
        row["status"] = "marker_control_failed"
    else:
        row["status"] = (
            "marker_supported_xyz"
            if marker["target"]["status"] == "full_marker_gate"
            else "conditional_xyz"
        )
        row["position_ecef_m"] = list(struct.unpack("<3d", packed))


def scan(raw, arc, source, max_cfo):
    rate = arc.sample_rate
    c = arc.center_bin
    sss, pn = axis_model("X")[1::2]
    templates = sync_templates(sss, c, arc.width)
    models = [field_model(axis, c, RATE) for axis in "XYZ"]
    phases = resource_phase(DATA, pn)
    outputs, wrong_lag = [], []
    block = round(FRAME_BLOCK_S * rate)
    pad = round(50e-6 * rate)
    for core in range(0, len(raw), block):
        stop = min(core + block, len(raw))
        left, right = max(0, core - pad), min(len(raw), stop + pad)
        if rate == RATE and arc.shift == 0:
            iq = raw[left:right]
        else:
            iq = convert(raw[left:right], rate, arc.shift, min(rate, RATE))
        detections, controls = acquisition(iq, templates, max_cfo)
        groups = (detections, outputs, True), (controls, wrong_lag, False)
        for rows, saved, read_payload in groups:
            for row in rows:
                start, cfo = row.pop("sample_index"), row["cfo_hz"]
                native = left + start * rate / RATE
                if not core <= native < stop:
                    continue
                row["sample_index"] = round(native + source["start_sample"])
                row["sample_time_s"] = (native + source["start_sample"]) / rate
                if "verification" in source:
                    row["hardware_sample_counter"] = (
                        source["verification"]["first_sample_sequence"] + row["sample_index"]
                    )
                saved.append(row)
                if not read_payload:
                    continue
                guard = 0 if rate == RATE and arc.shift == 0 else 64
                if start < guard or start + T.max() + guard >= len(iq):
                    row["status"] = "payload_outside_iq"
                    continue
                values = np.stack([field(iq, start, cfo, model) for model in models], axis=1)
                for idx, model in enumerate(models):
                    eligible = arc.covered(model["bins"], cfo)
                    values[:2, idx, ~eligible[:-1]] = np.nan
                    values[2, idx, ~eligible[1:]] = np.nan
                evidence = marker_evidence(iq, start, cfo, arc, sss, pn, phases)
                qualify(row, values, evidence)
    return outputs, wrong_lag


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--verifier", type=Path, help="Offline verifier executable as a Python script")
    p.add_argument("--sample-rate-hz", type=int, help="Raw IQ native rate")
    p.add_argument("--capture-center-hz", type=float, help="Tuner center, same RF or IF as carrier")
    p.add_argument("--carrier-hz", type=float, required=True, help="Nominal OFDM channel midpoint")
    p.add_argument("--bandwidth-hz", type=float, help="Raw IQ nominal full passband width")
    p.add_argument("--usable-low-offset-hz", type=float, help="Measured lower edge from tuner")
    p.add_argument("--usable-high-offset-hz", type=float, help="Measured upper edge from tuner")
    p.add_argument("--max-cfo-hz", type=int, default=DEFAULT_CFO_HZ)
    p.add_argument("--start-sample", type=int, default=0)
    p.add_argument("--sample-count", type=int)
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    path, output = a.source.resolve(), a.output.resolve()
    if path == output or path in output.parents or output.is_relative_to("/mnt/qnap01"):
        p.error("output must be outside the input and the read-only QNAP")
    rate, center, width = a.sample_rate_hz, a.capture_center_hz, a.bandwidth_hz
    if not 100_000 <= a.max_cfo_hz <= 10_000_000:
        p.error("max CFO must be between 100 kHz and 10 MHz")
    try:
        if a.verifier:
            if any(v is not None for v in (rate, center, width)):
                raise ValueError("sealed IQ uses attested rate, tuner center and RF bandwidth")
            raw, source = read_sealed(path, a.verifier.resolve(), a.start_sample, a.sample_count)
            rec = source["verification"]
            rate, center, width = rec["sample_rate_hz"], rec["actual_if_hz"], rec["rf_bandwidth_hz"]
        else:
            if any(v is None for v in (rate, center, width)):
                raise ValueError("raw IQ requires sample rate, capture center and bandwidth")
            raw, source = read_raw(path, a.start_sample, a.sample_count)
        arc = aperture(
            rate, center, a.carrier_hz, width, a.usable_low_offset_hz, a.usable_high_offset_hz
        )
        outputs, wrong_lag = scan(raw, arc, source, a.max_cfo_hz)
    except subprocess.CalledProcessError as exc:
        p.error(f"sealed IQ verification failed: {exc.stderr.decode(errors='replace').strip()}")
    except (OSError, ValueError, KeyError) as exc:
        p.error(str(exc))
    counts = {}
    for row in outputs:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    result = {
        "schema": "leo.research.fixed-wide-xyz/v1",
        "source": source,
        "sample_rate_hz": rate,
        "processing_rate_hz": RATE,
        "capture_center_hz": center,
        "carrier_hz": arc.carrier,
        "digital_center_shift_hz": arc.shift,
        "nominal_rf_bandwidth_hz": width,
        "usable_offsets_hz": [arc.low, arc.high],
        "usable_offset_provenance": arc.provenance,
        "guard_hz_per_carrier_cell": EDGE_GUARD_HZ,
        "max_abs_cfo_hz": a.max_cfo_hz,
        "xyz_covered_at_zero_cfo": bool(arc.covered(XYZ_BINS, 0).all()),
        "xyz_covered_through_cfo_search": bool(
            arc.covered(XYZ_BINS, 0, reserve=a.max_cfo_hz).all()
        ),
        "assumed_layout": {
            "directory_bytes": DIRECTORY_BYTES,
            "first_record_ordinal": RECORD_ORDINAL,
            "symbol_after_pss": 2,
        },
        "word_format": {
            "raw": "Three X/Y/Z IEEE 754 binary64 words in little-endian byte order.",
            "bit_order": "Least significant bit first within each word.",
            "significant_prefix": f"Binary64 bits {SIGNIFICANT_LSB}–63, right-shifted unsigned.",
            "integrity": "The significant prefix and full word use the same hard decisions.",
        },
        "qualification": {
            "minimum_axis_phase_projection": AXIS_SCORE_MIN,
            "minimum_control_margin": CONTROL_MARGIN_MIN,
            "control_detail": (
                "Compare wrong-symbol phase. Screen adjacent-carrier words by broad orbital radius "
                "because phase coherence is shared by adjacent data carriers in the same symbol."
            ),
            "orbital_radius_range_m": ORBIT_RADIUS_RANGE_M,
            "marker": "Documented marker training, holdout and independent carriers.",
            "limitations": (
                "Nominal bandwidth is a geometric assumption. Directory CRC, Code 5 parity, "
                "transmitter identity and individual XYZ bits are unverified. "
                "CFO is fitted per sync pair and held fixed through the payload."
            ),
        },
        "sync_pairs": len(outputs),
        "wrong_lag_sync_pairs": len(wrong_lag),
        "counts": counts,
        "candidates": outputs,
        "wrong_lag": wrong_lag,
    }
    payload = json.dumps(result, indent=2, allow_nan=False) + "\n"
    try:
        with output.open("x") as stream:
            stream.write(payload)
    except OSError as exc:
        p.error(str(exc))


if __name__ == "__main__":
    main()
