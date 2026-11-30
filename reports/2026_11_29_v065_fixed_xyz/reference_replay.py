"""Score blind fixed-band XYZ reads against the UT exemplar250-257 full-band reference."""

import argparse
import hashlib
import json
import struct
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from burst_replay import CENTER_BIN, IF_HZ, WIDTH, decode
from scipy import fft

from leo.analysis.starlink.interior_waveform import RATE, SPACING

REPORTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPORTS / "2026_11_27_sample_rate_fields"))
from replay_id_rates import PUBLIC_SHA, SOURCE_RATE, nd, project_ci16  # noqa: E402

REFERENCE = REPORTS / "2026_11_27_multitrack_code5/fields/reference-and-coverage.json"
PUBLIC_SOURCE = (
    "https://rnl-data.ae.utexas.edu/datastore/supplementaryMaterial/"
    "qin-starlink-pilots/raw-iq-data/exemplar250-257.zip"
)
MATCH_S = 0.6e-6  # Same post-decode timing tolerance as the coordinate-rate replay.
PAYLOADS = ("payload_hex", "next_symbol_hex", "next_carrier_hex")


def sha256_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def project_reference(iq_path):
    raw, digest = nd.load_samples(iq_path, "ci16", 0, None)
    if digest != PUBLIC_SHA:
        raise ValueError("Expected the published UT exemplar250-257 IQ")
    raw *= np.exp(-2j * np.pi * CENTER_BIN * SPACING * np.arange(len(raw)) / SOURCE_RATE).astype(
        "complex64"
    )
    return project_ci16(raw, RATE, WIDTH)


def complex_iq(legs):
    return legs[:, 0].astype("float32") + 1j * legs[:, 1].astype("float32")


def measured_projection(raw, profile):
    """Apply measured relative voltage gains in Fourier space with no added phase."""
    if (
        profile["sample_rate_hz"] != RATE
        or profile["rx_lo_hz"] != IF_HZ
        or not profile["matched_tone_relative_rx_response"]
    ):
        raise ValueError("Passband must describe the fixed v0.65 60 MS/s matched-tone sweep")
    offsets, db = np.array(sorted((p["offset_hz"], p["response_db"]) for p in profile["points"])).T
    gaps = np.diff(offsets)
    if (
        len(gaps) < 1
        or not np.isfinite([offsets, db]).all()
        or min(gaps) <= 0
        or max(gaps) > profile["maximum_interpolation_gap_hz"]
        or offsets[0] > -WIDTH / 2
        or offsets[-1] < WIDTH / 2
    ):
        raise ValueError("Passband requires finite, distinct measurements spanning the FIR band")
    grid = fft.fftfreq(len(raw), 1 / RATE)
    db_grid = np.interp(grid, offsets, db, left=-np.inf, right=-np.inf)
    shaped = fft.ifft(fft.fft(raw) * np.power(10, db_grid / 20).astype("float32"))
    legs = np.column_stack((shaped.real, shaped.imag))
    return np.rint(legs * (30_000 / abs(shaped).max())).astype("<i2")


def bit_errors_by_axis(hex_word, expected):
    observed = bytes.fromhex(hex_word)
    if len(observed) != len(expected) or len(expected) != 24:
        raise ValueError("Expected three little-endian binary64 words")
    return [
        sum(
            (a ^ b).bit_count()
            for a, b in zip(observed[i : i + 8], expected[i : i + 8], strict=True)
        )
        for i in (0, 8, 16)
    ]


def score(candidates, epochs, reference):
    """Pair by timing only. Ambiguous or unannotated candidates receive no bit score."""
    matches = [
        [frame for frame, toa in epochs.items() if abs(c["sample_index"] / RATE - toa) <= MATCH_S]
        for c in candidates
    ]
    multiplicity = Counter(frame for possible in matches for frame in possible)
    scored, unscored = [], []
    totals = {key: {"errors_by_axis": [0, 0, 0], "exact_xyz_frames": 0} for key in PAYLOADS}
    for c, possible in zip(candidates, matches, strict=True):
        if len(possible) != 1 or multiplicity[possible[0]] != 1:
            unscored.append({"sample_index": c["sample_index"], "compatible_frames": possible})
            continue
        frame = possible[0]
        expected = struct.pack("<3d", *reference[frame]["position_ecef_m"])
        errors = {key: bit_errors_by_axis(c[key], expected) for key in PAYLOADS}
        for key, axis_errors in errors.items():
            counts = totals[key]
            counts["exact_xyz_frames"] += int(sum(axis_errors) == 0)
            counts["errors_by_axis"] = [
                a + b for a, b in zip(counts["errors_by_axis"], axis_errors, strict=True)
            ]
        scored.append(
            {
                "frame": frame,
                "sample_index": c["sample_index"],
                "cfo_hz": c["cfo_hz"],
                "sync": c["sync"],
                "timing_error_ns": (c["sample_index"] / RATE - epochs[frame]) * 1e9,
                "payload_hex": c["payload_hex"],
                "reference_hex": expected.hex(),
                "errors_by_axis": errors,
            }
        )
    return {
        "sync_gated_candidates": len(candidates),
        "scored_frames": len(scored),
        "unscored_candidates": len(unscored),
        "unmatched_or_ambiguous_reference_frames": sorted(
            set(epochs) - {r["frame"] for r in scored}
        ),
        "scored_bits_per_axis": 64 * len(scored),
        "totals": totals,
        "frames": scored,
        "unscored": unscored,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "iq", type=Path, help="Published exemplar250-257.bin with adjacent sliceInfo.json"
    )
    p.add_argument("--passband", type=Path, required=True, help="60m/passband.json from v0.65")
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    ideal = project_reference(args.iq)
    raw = complex_iq(ideal)
    profile = json.loads(args.passband.read_text())
    measured = measured_projection(raw, profile)
    projections = {"nominal_fir": ideal, "measured_relative_amplitude": measured}
    # Acquire and extract before reading any timing annotation or full-band position data.
    decoded = {key: decode(complex_iq(legs)) for key, legs in projections.items()}

    sidecar = args.iq.with_name("sliceInfo.json")
    annotations = json.loads(sidecar.read_text())["frameSet"]
    epochs = dict(zip(annotations["index"], annotations["toa_s"], strict=True))
    truth = json.loads(REFERENCE.read_text())
    reference = {row["frame"]: row for row in truth["ut_reference"]}
    if (
        truth["ut_iq_sha256"] != PUBLIC_SHA
        or set(epochs) != set(reference)
        or len(epochs) != len(annotations["index"])
        or len(reference) != len(truth["ut_reference"])
        or any(
            row["failed_code5_parity_checks"] or row["directory_bytes"] != 24
            for row in reference.values()
        )
    ):
        raise ValueError("Reference and epoch set must describe the same verified 24-byte layout")
    output = {
        "input_source": PUBLIC_SOURCE,
        "input_iq_sha256": PUBLIC_SHA,
        "annotation_sha256": sha256_file(sidecar),
        "full_band_reference_sha256": sha256_file(REFERENCE),
        "relative_passband_sha256": sha256_file(args.passband),
        "reference_frames": sorted(epochs),
        "post_decode_match_tolerance_us": MATCH_S * 1e6,
        "input_rate_hz": SOURCE_RATE,
        "sample_rate_hz": RATE,
        "nominal_fir_width_hz": WIDTH,
        "center_bin": CENTER_BIN,
        "samples": len(raw),
        "projection": "Recenter the public recording by the fixed XYZ carrier midpoint. "
        "Kaiser FIR resampling followed by CI16 quantization to a peak complex magnitude of "
        "30000. For the second replay additionally apply the interpolated measured relative "
        "gain in dB, zero gain outside the sweep, zero added phase, then requantize.",
        "scoring": "Pass only the projected IQ to the fixed 24-byte-layout decoder. Match "
        "both ways by timing alone, then compare three 64-bit little-endian ECEF words.",
        "runs": {
            key: {
                "ci16_sha256": hashlib.sha256(memoryview(projections[key]).cast("B")).hexdigest(),
                "timing_subbands": result["timing_subbands"],
                **score(result["candidates"], epochs, reference),
            }
            for key, result in decoded.items()
        },
    }
    args.output.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
