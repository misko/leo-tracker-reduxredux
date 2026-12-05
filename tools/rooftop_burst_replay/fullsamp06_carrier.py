"""Experimental direct XYZ reads calibrated on labeled D24 words in rooftop backgrounds.

Input dimensions are frame, phase reader, placement, coordinate and LSB-first
bit. A positive output favors zero. The two phase readers share the same IQ.
"""

import hashlib
import json
from pathlib import Path

import numpy as np

MODEL = Path(__file__).with_name("fullsamp06_carrier_calibration.json")
MODEL_SHA256 = "7f7f0c1f715b85e90ae72b3ef02d92bcdfb0292754a2fdbdf08ad8c0bb001458"
FEATURES = ("joint", "short", "joint_frame", "short_frame", "joint_contrast", "short_contrast")


def load_model(path=MODEL):
    """Open the calibrated artifact pinned to this experiment."""
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != MODEL_SHA256:
        raise ValueError("FULLSAMP06 carrier calibration digest mismatch")
    model = json.loads(data)
    if model["features"] != list(FEATURES) or model["schema"] != "xyz.carrier-confidence/1":
        raise ValueError("Unknown carrier calibration")
    return model


def _readings(soft, placement):
    readings = np.asarray(soft)
    if readings.ndim != 5 or readings.shape[1:] != (2, 4, 3, 64) or not 0 <= placement < 4:
        raise ValueError("Expected soft[frame,2,4,3,64] and placement in range(4)")
    return readings


def features(soft, placement=0):
    """Each feature reverses sign when both projections of the selected bit reverse."""
    readings = _readings(soft, placement)
    low = readings[..., :16].astype(np.float64)
    joint, short = np.clip(low[:, :, placement], -1.0, 1.0).transpose(1, 0, 2, 3)
    rivals = np.delete(np.abs(low), placement, axis=2).max(axis=2)
    frame = 2 * (np.mean(np.abs(readings[:, 0, placement]), axis=(1, 2))[:, None, None] - 0.5)
    return np.stack(
        (
            joint,
            short,
            joint * frame,
            short * frame,
            joint * (np.abs(joint) - rivals[:, 0]),
            short * (np.abs(short) - rivals[:, 1]),
        ),
        axis=-1,
    )


def read_low(soft, model, placement=0):
    """Return signed confidence 2P(zero)−1 at all 16 low bits on each axis."""
    terms = features(soft, placement)
    coef = np.asarray(model["coefficients"], dtype=float)
    return np.tanh(0.5 * np.sum(terms * coef, axis=-1))


def training_soft(soft, model):
    """Return the baseline target projection average with calibrated low-bit weights."""
    readings = _readings(soft, 0)
    out = np.clip(readings[:, :, 0].mean(axis=1, dtype=np.float32), -1.0, 1.0)
    out[:, :, :16] = read_low(readings, model)
    return out


def baseline_calls(soft, placement=0):
    """Return +1 for zero, −1 for one and 0 for an abstention under the reference direct gate."""
    low = _readings(soft, placement)[..., :16]
    joint, short = low[:, :, placement].transpose(1, 0, 2, 3)
    rivals = np.delete(np.abs(low), placement, axis=2).max(axis=2)
    ok = (
        (joint * short > 0)
        & (abs(joint) >= 0.65)
        & (abs(short) >= 0.65)
        & (abs(joint) > rivals[:, 0])
        & (abs(short) > rivals[:, 1])
    )
    return np.where(ok, np.sign(joint), 0).astype(np.int8)


def direct_calls(soft, model, placement=0):
    """Use the per-axis thresholds frozen on held-out development words and backgrounds."""
    score = read_low(soft, model, placement)
    thresholds = np.asarray(model["direct_thresholds"])[None, :, None]
    return np.where(abs(score) >= thresholds, np.sign(score), 0).astype(np.int8)
