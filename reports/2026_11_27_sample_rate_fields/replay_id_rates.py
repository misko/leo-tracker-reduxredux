"""Compare the same public wideband IQ at 10 and 15 MS/s using blind ID acquisition."""

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from scipy import io, signal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "2026_11_26_codeword_capture/code5"))
import narrow_directory as nd
import ten_msps

PUBLIC_SHA = "c69e82022d45173cdcaf1a5fdc8a2b864e2d61e85ae819af54b16002044adae3"
SOURCE_RATE = 250_000_000
CENTER = -71


def project_ci16(mixed, rate, width):
    ratio = Fraction(rate, SOURCE_RATE)
    up, down = ratio.numerator, ratio.denominator
    taps = signal.firwin(48 * down + 1, width / 2, fs=SOURCE_RATE * up, window=("kaiser", 8.6))
    narrow = signal.resample_poly(mixed, up, down, window=taps.astype("float32"))
    if len(narrow) * down != len(mixed) * up:
        raise ValueError("unexpected projection sample count")
    scale = 30000 / np.max(abs(narrow))
    return np.rint(np.column_stack((narrow.real, narrow.imag)) * scale).astype("<i2")


def evaluate(mixed, sss, rate, width):
    quantized = project_ci16(mixed, rate, width)
    ratio = Fraction(rate, SOURCE_RATE)
    data = quantized[:, 0].astype("float32") + 1j * quantized[:, 1].astype("float32")
    args = SimpleNamespace(
        rate=rate,
        bandwidth=width,
        center_bin=CENTER,
        input_offset=CENTER * nd.SPACING,
        cfo_span=400_000,
        cfo_step=100_000,
        score_gate=1.15,
        guard=100_000,
    )
    full_words = defaultdict(Counter)
    original_reads = ten_msps.reads

    def count_full_words(row, pn, shift):
        # The receiver's display truncates counts to twelve entries per shift. Count every
        # full-width hypothesis at every epoch while preserving the reader's return value.
        candidates = original_reads(row, pn, shift)
        full_words[shift].update(
            {f"L{length}/{number}" for length, mask, number, _ in candidates if mask == 0x7FFF}
        )
        return candidates

    with patch.object(ten_msps, "reads", count_full_words):
        summary = ten_msps.analyse(data, sss, args)
    return {
        "sample_rate_hz": rate,
        "nominal_lowpass_width_hz": width,
        "resample_up_down": [ratio.numerator, ratio.denominator],
        "projection_samples": len(data),
        "projection_ci16_sha256": hashlib.sha256(quantized.tobytes()).hexdigest(),
        "sync_proposals": summary["sync_proposals"],
        "full_low15_epoch_counts_by_resource_shift": dict(sorted(full_words.items())),
        "unshifted_full_read_epochs_at_15mhz_processing_rate": [
            f["start_15m"]
            for f in summary["frames"]
            if any(h["mask"] == 0x7FFF for h in f["hypotheses"])
        ],
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("iq", type=Path)
    p.add_argument("sss", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    samples, digest = nd.load_samples(a.iq, "ci16", 0, None)
    if digest != PUBLIC_SHA or hashlib.sha256(a.sss.read_bytes()).hexdigest() != nd.SSS_SHA:
        raise ValueError("unexpected public IQ or reference template")
    sss = io.loadmat(a.sss)["sssVecFull"].ravel()
    samples *= np.exp(
        -2j * np.pi * CENTER * nd.SPACING / SOURCE_RATE * np.arange(len(samples))
    ).astype("complex64")
    result = {
        "input_sha256": digest,
        "sss_sha256": nd.SSS_SHA,
        "input_source": "https://rnl-data.ae.utexas.edu/datastore/supplementaryMaterial/qin-starlink-pilots/raw-iq-data/exemplar250-257.zip",
        "center_bin": CENTER,
        "input_duration_s": len(samples) / SOURCE_RATE,
        "rates": [
            evaluate(samples, sss, rate, bw)
            for rate, bw in ((10_000_000, 8_000_000), (15_000_000, 12_000_000))
        ],
    }
    a.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
