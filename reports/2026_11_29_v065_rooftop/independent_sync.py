"""Direct time/frequency matched-filter cross-check for short channel-2 bursts."""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy import signal

from leo.analysis.starlink.interior_waveform import RATE, SLOT, TRIM

FIXED = Path(__file__).resolve().parents[1] / "2026_11_29_v065_fixed_xyz"
sys.path.insert(0, str(FIXED))
import burst_replay as burst  # noqa: E402
import reference_replay as public  # noqa: E402

GRID = np.arange(-1_200_000, 1_200_001, 100_000)
LAGS = (SLOT, SLOT + 100)
REFINED_MIN_EACH = 0.25
REFINED_MIN_SUM = 0.70


def refine(samples, templates, seed, carrier, lag):
    """Jointly refine the arrival sample and CFO for the chosen PSS–SSS separation."""
    length = len(templates[0])
    cuts = seed + np.arange(-15, 16)
    if cuts[0] < 0 or cuts[-1] + lag + length > len(samples):
        return None
    frequencies = carrier + np.arange(-80_000, 80_001, 10_000)
    n = np.arange(length)
    rotation = np.exp(-2j * np.pi / RATE * n[:, None] * frequencies).astype("complex64")
    powers = []
    for shift, template in zip((0, lag), templates, strict=True):
        data = samples[cuts[:, None] + shift + n]
        data /= np.maximum(np.linalg.norm(data, axis=1, keepdims=True), 1e-12)
        powers.append(abs(data @ (rotation * template.conj()[:, None])))
    i, j = np.unravel_index((powers[0] + powers[1]).argmax(), powers[0].shape)
    score = [float(p[i, j]) for p in powers]
    if min(score) < REFINED_MIN_EACH or sum(score) < REFINED_MIN_SUM:
        return None
    return dict(sample_index=int(cuts[i] - TRIM), cfo_hz=int(frequencies[j]), sync=score)


def direct(samples):
    refs = burst.sync_templates(burst.axis_model("X")[1], burst.CENTER_BIN, burst.WIDTH)
    templates = [t / np.linalg.norm(t) for t in refs]
    length = len(templates[0])
    n = np.arange(length)
    energy = np.r_[0, np.cumsum(abs(samples) ** 2, dtype=np.float64)]
    norm = np.sqrt(np.maximum(energy[length:] - energy[:-length], 1e-12)).astype("float32")
    scores = {lag: np.zeros(len(norm) - lag, dtype="float32") for lag in LAGS}
    cfo_grid = {lag: np.zeros(len(s), dtype="int32") for lag, s in scores.items()}
    for carrier in GRID:
        rotation = np.exp(-2j * np.pi / RATE * carrier * n).astype("complex64")
        pss, sss = (
            abs(signal.oaconvolve(samples, (t.conj() * rotation)[::-1], mode="valid")) / norm
            for t in templates
        )
        for lag in LAGS:
            p, s = pss[:-lag], sss[lag:]
            joint = p + s
            keep = (np.minimum(p, s) >= 0.20) & (joint >= 0.58) & (joint > scores[lag])
            scores[lag][keep] = joint[keep]
            cfo_grid[lag][keep] = carrier
    models = [burst.field_model(a, burst.CENTER_BIN, burst.WIDTH) for a in "XYZ"]
    out = {}
    for lag in LAGS:
        peaks, _ = signal.find_peaks(scores[lag], height=0.58, distance=64)
        rows = []
        for seed in peaks:
            row = refine(samples, templates, int(seed), int(cfo_grid[lag][seed]), lag)
            if row is None:
                continue
            pos = row["sample_index"]
            if pos < 0 or pos + burst.T.max() >= len(samples):
                continue
            if lag == SLOT:
                values = np.concatenate(
                    [burst.field(samples, pos, row["cfo_hz"], model) for model in models], axis=1
                )
                if not np.isfinite(values).all():
                    continue
                for key, bits in zip(public.PAYLOADS, values.real < 0, strict=True):
                    row[key] = np.packbits(bits, bitorder="little").tobytes().hex()
            rows.append(row)
        out["paired" if lag == SLOT else "wrong_lag"] = rows
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input", type=Path)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--verifier", type=Path)
    group.add_argument("--public", action="store_true")
    a = p.parse_args()
    if a.public:
        iq = public.complex_iq(public.project_reference(a.input))
        digest = public.PUBLIC_SHA
    else:
        iq, receipt = burst.read_burst(a.input, a.verifier)
        digest = receipt["source_capture_sha256"]
    result = direct(iq)
    result["source_sha256"] = digest
    if a.public:
        sidecar = json.loads(a.input.with_name("sliceInfo.json").read_text())["frameSet"]
        truth = json.loads(public.REFERENCE.read_text())["ut_reference"]
        result["scored"] = public.score(
            result["paired"],
            dict(zip(sidecar["index"], sidecar["toa_s"], strict=True)),
            {v["frame"]: v for v in truth},
        )
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
