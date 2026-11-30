"""Read a v0.65 sealed channel-2 burst and extract candidate 24-byte-layout XYZ fields."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "2026_11_28_coordinate_rates"))
from coordinate_replay import T, axis_model, field, field_model  # noqa: E402
from marker_replay import find_clock, refine_slot  # noqa: E402

from leo.analysis.starlink.interior_waveform import RATE, SPACING, TRIM, sync_templates
from leo.analysis.starlink.position_sync import SOURCE_RATE

IF_HZ = 1_342_343_750
WIDTH = 56_000_000
CENTER_BIN = 73.5


def read_burst(directory, verifier):
    verification = subprocess.run(
        [sys.executable, str(verifier), str(directory)],
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    )
    receipt = json.loads(verification.stdout)
    if (
        receipt["schema"] != "spf.fixed-highrate-verification/v1"
        or not receipt["verified"]
        or (receipt["sample_rate_hz"], receipt["requested_if_hz"], receipt["rf_bandwidth_hz"])
        != (RATE, IF_HZ, WIDTH)
        or receipt["frames"] != 2
        or len(receipt["iq_sha256"]) != 2
    ):
        raise ValueError("expected a verified 60 MS/s channel-2 burst with a 56 MHz RF filter")

    chunks = []
    for index, expected in enumerate(receipt["iq_sha256"]):
        payload = (directory / f"frame-{index:04d}.ci16").read_bytes()
        if hashlib.sha256(payload).hexdigest() != expected:
            raise ValueError(f"IQ hash disagrees with verification for refill {index}")
        pairs = np.frombuffer(payload, dtype="<i2").reshape(-1, 2)
        chunks.append(pairs[:, 0].astype(np.float32) + 1j * pairs[:, 1].astype(np.float32))
    samples = np.concatenate(chunks)
    if samples.size != receipt["samples_per_rx"]:
        raise ValueError("decoded sample count disagrees with the receipt")
    return samples, receipt


def decode(samples):
    """Fit one frame clock to IQ and return each gated field and its two resource controls."""
    sss = axis_model("X")[1]
    traces = samples[None, :]
    fit, subbands = find_clock(traces, RATE, CENTER_BIN * SPACING, WIDTH, sss)
    result = {"timing_subbands": subbands, "candidates": []}
    if fit is None:
        return result
    refs = sync_templates(sss, CENTER_BIN, WIDTH)
    models = [field_model(axis, CENTER_BIN, WIDTH) for axis in "XYZ"]
    for tick in fit.slot_samples:
        predicted = round(tick * RATE / SOURCE_RATE) - TRIM
        match = refine_slot(traces, refs, predicted, fit.cfo_hz)
        if match is None:
            continue
        _, start, cfo, scores = match
        if min(scores) < 0.25 or sum(scores) < 0.70 or start < 0 or start + T.max() >= len(samples):
            continue
        products = np.concatenate([field(samples, start, cfo, model) for model in models], axis=1)
        if not np.isfinite(products).all():
            continue
        packed = np.packbits(products.real < 0, axis=1, bitorder="little")
        result["candidates"].append(
            {
                "sample_index": start,
                "cfo_hz": cfo,
                "sync": list(scores),
                "payload_hex": packed[0].tobytes().hex(),
                "next_symbol_hex": packed[1].tobytes().hex(),
                "next_carrier_hex": packed[2].tobytes().hex(),
            }
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--verifier", type=Path, required=True, help="release scripts/v065/verify.py"
    )
    args = parser.parse_args()
    samples, receipt = read_burst(args.directory, args.verifier)
    result = decode(samples)
    result["assumed_directory_bytes"] = 24
    result["verification"] = receipt
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
