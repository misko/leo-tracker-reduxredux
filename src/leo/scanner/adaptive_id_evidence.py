"""Pinned narrow-band spacecraft number reader and physical-activity evidence for one dwell."""

import hashlib
import importlib
import json
import sys
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.io import loadmat

from leo.acquisition.adaptive_id import BANKS, RATE, WIDTH, frequencies
from leo.scanner import adaptid02
from leo.scanner.adaptid01 import receipt, supporting_evidence

DECODER = Path("/opt/leo-satellite-id/decoder/releases/20261127-v2")
SOURCES_SHA256 = "43288ec0791956bdb11dabe31695150862bdf052633bcc26a2f0ea6cdc659933"
SPLIT_SEED = 20261206


@lru_cache(maxsize=1)
def load_reader():
    """Verify the station release before loading its timing, phase and marker readers."""
    manifest = (DECODER / "sources.json").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != SOURCES_SHA256:
        raise ValueError("unexpected narrow-ID source manifest")
    for name, digest in json.loads(manifest).items():
        if name.endswith((".py", ".mat")):
            if hashlib.sha256((DECODER / name).read_bytes()).hexdigest() != digest:
                raise ValueError(f"narrow-ID reference mismatch: {name}")
            prior = sys.modules.get(Path(name).stem)
            if prior is not None and Path(prior.__file__).resolve() != DECODER / name:
                raise RuntimeError(f"conflicting narrow-ID module already loaded: {name}")
    sys.path.insert(0, str(DECODER))
    try:
        module = importlib.import_module("scan_decode")
    finally:
        sys.path.pop(0)
    return module, loadmat(DECODER / "sssVec.mat")["sssVecFull"].ravel()


def decode_id(iq, *, include_phase=False, frame_holdout=False):
    """Score the dominant blind timing cluster in one continuous ID observation."""
    row = dict(
        status="abstain",
        number_low15=None,
        id_mask=0,
        layout_bytes=24,
        epochs=0,
        measured_epochs=0,
        reader_sources_sha256=SOURCES_SHA256,
        random_split_seed=SPLIT_SEED,
    )
    if len(iq) <= 7 * RATE / 750:
        return row | {"reason": "less than the span of eight measured frame starts"}
    reader, sss = load_reader()
    seeds = reader.acquire(iq, RATE, WIDTH, -71, 250_000, sss)
    row["preamble_seeds"] = len(seeds)
    if len(seeds) < 8:
        return row | {"reason": "fewer than eight paired-preamble proposals"}
    try:
        times, offsets, measured, track = reader.pool.timing_track(seeds, len(iq))
    except ValueError as exc:
        return row | {"reason": str(exc)}
    row.update(
        epochs=len(times),
        measured_epochs=int(sum(measured)),
        measured_starts=[
            {"epoch": int(index), "sample_offset": float(times[index])}
            for index in np.flatnonzero(measured)
        ],
        timing=track,
    )
    if len(times) < 16:
        return row | {"reason": "fewer than sixteen epochs on the timing track"}
    correct, wrong_symbol, quality = reader.pool.extract(iq, times, offsets, sss)
    wrong_time, _, _ = reader.pool.extract(iq, times + 3200, offsets, sss)
    phase_null, _, _ = reader.pool.extract(iq, times, offsets, sss, phase_null=True)
    if frame_holdout:
        return row | adaptid02.evaluate(
            reader.pool,
            (correct, wrong_symbol, wrong_time, phase_null),
            times,
            offsets,
            measured,
            quality,
            SPLIT_SEED,
            include_phase=include_phase,
        )
    # The frozen fitter divides input rows in half. One permutation gives every
    # placement and both weightings exactly the same random partition.
    order = np.random.default_rng(SPLIT_SEED).permutation(len(times))
    result = reader.full_fit(
        correct[order], quality[order], wrong_symbol[order], wrong_time[order], phase_null[order]
    )
    fit = result["decision"]
    number = fit["number"]
    row.update(
        qualified_controls=fit["qualified_controls"],
        reasons=fit["reasons"],
        random_split_sizes=[len(order) // 2, len(order) - len(order) // 2],
        marker_checks={
            method: dict(
                subset_a_number=score["early_number"],
                subset_b_number=score["late_number"],
                subset_a_held=score["early_held"],
                subset_b_held=score["late_held"],
            )
            for method, score in fit["primary_fits"].items()
        },
    )
    if number is not None and not fit["qualified_controls"] and not fit["reasons"]:
        row.update(status="conditional_low15", number_low15=number, id_mask=0x7FFF)
    if include_phase:
        try:
            row["adaptid01"] = supporting_evidence(
                reader.pool,
                (correct, wrong_symbol, wrong_time, phase_null),
                times,
                offsets,
                measured,
                quality,
                SPLIT_SEED,
                result["fits"],
            )
        except Exception as exc:
            # A diagnostic failure must preserve the independently qualified RF decision.
            row["adaptid01"] = receipt("error", f"{type(exc).__name__}: {exc}")
    return row


def _unreadable(status, reason, flags):
    return dict(
        status=status,
        activity_state=status,
        training_label=None,
        reason=reason,
        measured_epochs=0,
        measured_lock=False,
        number_low15=None,
        id_mask=0,
        quality_flags=flags,
        reader_sources_sha256=SOURCES_SHA256,
    )


def analyze_id_leg(
    iq,
    *,
    channel: int,
    actual_if_hz: int,
    quality_flags=(),
    include_phase=False,
    frame_holdout=False,
):
    """Return one identification and a positive/unlabeled activity decision for this ID dwell."""
    flags = list(quality_flags)
    samples = np.asarray(iq)
    if flags:
        return _unreadable("invalid", "receiver quality flags on ID science samples", flags)
    if samples.dtype != np.dtype("<i2") or samples.ndim != 2 or samples.shape[1] != 2:
        return _unreadable("invalid", "expected RX0 little-endian CI16 (samples, 2)", flags)
    if channel not in (*BANKS["1-4"], *BANKS["5-8"]):
        return _unreadable("invalid", "invalid Starlink channel", flags)
    nominal = frequencies("1-4" if channel <= 4 else "5-8", "lower")[channel]["id"]
    if not isinstance(actual_if_hz, (int, np.integer)) or abs(actual_if_hz - nominal) > 100:
        return _unreadable(
            "invalid", "actual IF outside the narrow reader's +/-100 Hz tuning tolerance", flags
        )
    try:
        if frame_holdout:
            row = decode_id(samples, include_phase=include_phase, frame_holdout=True)
        else:
            row = decode_id(samples, include_phase=True) if include_phase else decode_id(samples)
    except Exception as exc:
        return _unreadable("error", f"{type(exc).__name__}: {exc}", flags)
    lock = row["measured_epochs"] >= 8 and "timing" in row
    if row["status"] == "conditional_low15" and not lock:
        row.update(
            status="abstain",
            reason="fewer than eight measured clock epochs",
            number_low15=None,
            id_mask=0,
        )
    confirmed = lock and row["status"] == "conditional_low15"
    state = "id_confirmed_active" if confirmed else ("sync_only" if lock else "unknown")
    return row | dict(
        activity_state=state,
        training_label=1 if confirmed else None,
        measured_lock=lock,
        quality_flags=flags,
    )


def analyze_adaptid01_leg(iq, *, channel: int, actual_if_hz: int, quality_flags=()):
    """Offline replay entry point; acquisition uses the low-latency identification path."""
    row = analyze_id_leg(
        iq,
        channel=channel,
        actual_if_hz=actual_if_hz,
        quality_flags=quality_flags,
        include_phase=True,
    )
    if "adaptid01" not in row:
        status = "error" if row["status"] == "error" else "unavailable"
        row["adaptid01"] = receipt(status, row.get("reason", "no qualifying frame clock"))
    return row


def analyze_adaptid02_capture_leg(iq, *, channel: int, actual_if_hz: int, quality_flags=()):
    """Capture and feedback path using the same four-fold gate as replay."""
    return analyze_id_leg(
        iq,
        channel=channel,
        actual_if_hz=actual_if_hz,
        quality_flags=quality_flags,
        frame_holdout=True,
    ) | {"algorithm": adaptid02.ALGORITHM}


def analyze_adaptid02_leg(iq, *, channel: int, actual_if_hz: int, quality_flags=()):
    """Four-fold replay with per-frame carrier diagnostics."""
    row = analyze_id_leg(
        iq,
        channel=channel,
        actual_if_hz=actual_if_hz,
        quality_flags=quality_flags,
        include_phase=True,
        frame_holdout=True,
    )
    if "adaptid02" not in row:
        status = "error" if row["status"] == "error" else "unavailable"
        row["adaptid02"] = adaptid02.receipt(status, row.get("reason", "no qualifying frame clock"))
    return row | {"algorithm": adaptid02.ALGORITHM}
