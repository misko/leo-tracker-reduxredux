"""Fold the Starlink 750 Hz frame clock across an XYZ tuning visit."""

from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from scipy.signal import oaconvolve

from leo.analysis.starlink.interior_waveform import RATE, SLOT

SOURCE_RATE = 10_000_000
FRAME_PERIOD = SOURCE_RATE / 750
COARSE_CFO_HZ = tuple(range(-1_200_000, 1_200_001, 200_000))
# The largest wrong-lag score in 18,736 searches of the November 27 roof
# replay was 3.173287. Round up, then require two independent SSS controls.
MIN_FOLD_SCORE = 3.2
_DECIMATION = RATE // SOURCE_RATE
_SYMBOL_LAG = SLOT // _DECIMATION
_LAGS = tuple(_SYMBOL_LAG + delta for delta in (-1091, -739, -327, -161, 161, 327, 739, 1091))
_CONTROL_OFFSETS = np.array([offset for offset in range(-1120, 1121, 17) if abs(offset) >= 70])
_FOLD_EPOCHS = np.arange(14)
_COARSE_SKEWS = (-20, 0, 20)
_PHASE_COUNT = round(FRAME_PERIOD)
_BASE = 1500
_GUARD = 1200


@dataclass(frozen=True, slots=True)
class FoldedSync:
    """Clock phase and epoch indices use the first sample of the trimmed PSS."""

    qualified: bool
    score: float
    wrong_lag_score: float
    held_sss_score: float
    held_sss_control: float
    held_sss_code_rank: int | None
    coarse_cfo_hz: int
    cfo_hz: int
    sample_phase: int
    skew_ppm: float
    slot_samples: tuple[int, ...]


def _slot_offsets(epochs, skew_ppm):
    return np.rint(epochs * FRAME_PERIOD * (1 + skew_ppm * 1e-6)).astype(int)


def _frequency_rotations(frequencies, length):
    return np.exp(2j * np.pi * frequencies[:, None] * np.arange(length) / SOURCE_RATE)


def _matched_power(traces, energy, template):
    impulse = template[::-1].conj()
    pooled = np.zeros(energy.shape[1], dtype="float32")
    for raw, floor in zip(traces, energy, strict=True):
        power = abs(oaconvolve(raw, impulse, mode="valid")) ** 2 / floor
        pooled += power / max(float(power.mean()), 1e-12)
    return pooled / len(traces)


def _coarse_search(traces, refs, epochs, skews):
    length = refs.shape[1]
    integral = np.pad(np.cumsum(abs(traces) ** 2, axis=1, dtype=np.float64), ((0, 0), (1, 0)))
    energies = np.maximum(integral[:, length:] - integral[:, :-length], 1e-10).astype("float32")
    best_joint, best_shifted, best_primary = 0.0, 0.0, 0.0
    joint_cfo, joint_phase, joint_skew = 0, _BASE, 0
    primary_cfo, primary_epochs = 0, None
    secondary_score, secondary_control = 0.0, 0.0
    frequencies = np.array(COARSE_CFO_HZ)
    bank = (refs[None] * _frequency_rotations(frequencies, length)[:, None]).astype("complex64")
    for cfo, (primary, secondary) in zip(COARSE_CFO_HZ, bank, strict=True):
        ps = _matched_power(traces, energies, primary)
        ss = _matched_power(traces, energies, secondary)
        for skew in skews:
            slots = _BASE + _slot_offsets(epochs, skew)
            by_slot = np.stack([ps[t : t + _PHASE_COUNT] for t in slots])
            p = by_slot.mean(axis=0)
            s = np.mean([ss[t - _GUARD : t + _PHASE_COUNT + _GUARD] for t in slots], axis=0)
            combined = (p + s[_GUARD + _SYMBOL_LAG : _GUARD + _SYMBOL_LAG + _PHASE_COUNT]) / 2
            peak_index = int(combined.argmax())
            if combined[peak_index] > best_joint:
                best_joint = float(combined[peak_index])
                joint_cfo, joint_phase, joint_skew = cfo, _BASE + peak_index, skew
            best_shifted = max(
                best_shifted,
                max(
                    float((p + s[_GUARD + lag : _GUARD + lag + _PHASE_COUNT]).max())
                    for lag in _LAGS
                )
                / 2,
            )
            p_index = int(p.argmax())
            if p[p_index] > best_primary:
                best_primary = float(p[p_index])
                primary_cfo = cfo
                # Select three slots from primary synchronization alone.
                primary_epochs = slots[np.argsort(by_slot[:, p_index])[-3:]] + p_index
                indices = primary_epochs + _SYMBOL_LAG
                secondary_score = float(ss[indices].mean())
                secondary_control = float(
                    ss[indices[:, None] + _CONTROL_OFFSETS].mean(axis=0).max()
                )
    return (
        best_joint,
        best_shifted,
        joint_cfo,
        joint_phase,
        joint_skew,
        primary_cfo,
        primary_epochs,
        secondary_score,
        secondary_control,
    )


def _local_match(traces, indices, bank, baseline_count):
    """Normalized matched power at selected epochs, pooled across receivers."""
    iq = sliding_window_view(traces, bank.shape[0], axis=1)[:, indices]
    energy = np.maximum(np.sum(abs(iq) ** 2, axis=-1), 1e-20)
    matched = abs(iq @ bank) ** 2 / energy[:, :, None]
    baseline = np.maximum(matched[:, :baseline_count].mean(axis=1), 1e-20)
    return (matched[:, baseline_count:] / baseline[:, None]).mean(axis=0)


def _secondary_rank(traces, secondary, cfo, pss_epochs):
    # Equal magnitude spectrum and norm. Only the comparison codes' phases vary.
    rng = np.random.default_rng(34321)
    decoys = np.fft.ifft(
        abs(np.fft.fft(secondary)) * np.exp(2j * np.pi * rng.random((63, len(secondary)))), axis=1
    )
    rotations = _frequency_rotations(np.array([cfo]), len(secondary))[0]
    bank = (np.vstack([secondary, decoys]) * rotations).conj().T.astype("complex64").copy()
    baseline = rng.integers(500, traces.shape[1] - 500, size=512)
    powers = _local_match(traces, np.r_[baseline, pss_epochs] + _SYMBOL_LAG, bank, len(baseline))
    scores = powers.mean(axis=0)
    return int(1 + np.count_nonzero(scores[1:] >= scores[0]))


def _refine_clock(traces, refs, cfo, phase, epochs):
    frequencies = np.arange(cfo - 200_000, cfo + 200_001, 10_000)
    skew_step = 2.5 if len(epochs) == len(_FOLD_EPOCHS) else 0.5
    skews = np.arange(-25.0, 25.1, skew_step)
    phases = phase + np.arange(-2, 3)
    slots = phases[None, :, None] + _slot_offsets(epochs[None, None, :], skews[:, None, None])
    unique, lookup = np.unique(slots.ravel(), return_inverse=True)
    baseline = np.random.default_rng(34147).integers(50, traces.shape[1] - 150, size=1024)
    rotations = _frequency_rotations(frequencies, refs.shape[1])
    joint = 0
    for lag, ref in zip((0, _SYMBOL_LAG), refs, strict=True):
        bank = (rotations * ref).conj().T.astype("complex64").copy()
        joint += _local_match(traces, np.r_[baseline, unique] + lag, bank, len(baseline))
    score = joint[lookup].reshape(*slots.shape, len(frequencies)).mean(axis=2)
    skew_index, phase_index, cfo_index = np.unravel_index(score.argmax(), score.shape)
    return int(frequencies[cfo_index]), int(phases[phase_index]), float(skews[skew_index])


def _full_fold_count(samples, reference_length):
    tail = _BASE + _PHASE_COUNT + _GUARD + reference_length - 1
    return 1 + int((samples - tail) // (FRAME_PERIOD * (1 + max(_COARSE_SKEWS) * 1e-6)))


def refine_fold_candidate(samples, native_references, coarse_cfo, phase):
    """Refine a saved coarse hypothesis on the same 10 MS/s samples used to find it.

    References are unit-norm PSS/SSS at the native sample rate. The donor
    need not have passed acquisition. Another section must validate this clock.
    A donor too short for the acquisition grid returns None.
    """
    count = _full_fold_count(len(samples), native_references.shape[1])
    if count < len(_FOLD_EPOCHS):
        return None
    return _refine_clock(samples[None], native_references, coarse_cfo, phase, np.arange(count))


def search_folded_sync(traces, sync_references, *, fold_entire_visit=False):
    """Find clock and carrier in native complex IQ, with independent SSS controls.

    Input contains one or two quality-eligible receivers, as rows. The two
    reference rows use the waveform processing rate (60 MS/s). The returned
    score is a normalized matched-power fold, on its own scale. The rooftop
    long-dwell experiment can opt into a full window; ordinary scan calls
    retain their existing 14-epoch grid and qualification threshold.
    """
    raw = np.asarray(traces, dtype="complex64")
    refs = np.asarray(sync_references, dtype="complex64")[:, ::_DECIMATION]
    if raw.ndim != 2 or raw.shape[0] not in (1, 2):
        raise ValueError("folded position search needs one or two complex IQ rows")
    tail = _BASE + _PHASE_COUNT + _GUARD + refs.shape[1] - 1
    if raw.shape[1] < tail + _slot_offsets(_FOLD_EPOCHS, max(_COARSE_SKEWS))[-1]:
        return None
    epochs = _FOLD_EPOCHS
    skews = _COARSE_SKEWS
    if fold_entire_visit:
        count = _full_fold_count(raw.shape[1], refs.shape[1])
        if count > len(epochs):
            epochs = np.arange(count)
            skews = tuple(range(-20, 21, 5))
    # Peak excursions of the normalized mean are expected to shrink with
    # fold length. Keep the empirical 20 ms threshold as the reference and
    # retain per-visit wrong-lag, held-epoch, and matched-code controls.
    threshold = 1 + (MIN_FOLD_SCORE - 1) * float(np.sqrt(len(_FOLD_EPOCHS) / len(epochs)))
    refs = refs / np.linalg.norm(refs, axis=1, keepdims=True)
    (
        score,
        shifted,
        coarse,
        phase,
        skew,
        primary_cfo,
        primary_epochs,
        held,
        held_control,
    ) = _coarse_search(raw, refs, epochs, skews)
    rank = None
    predictions = ()
    cfo = coarse
    qualified = bool(score >= threshold and score > shifted and held > held_control)
    if qualified:
        rank = _secondary_rank(raw, refs[1], primary_cfo, primary_epochs)
        qualified = rank == 1
    if qualified:
        cfo, phase, skew = _refine_clock(raw, refs, coarse, phase, epochs)
        predicted = phase + _slot_offsets(np.arange(-1, raw.shape[1] // _PHASE_COUNT + 1), skew)
        predictions = tuple(int(p) for p in predicted if 0 <= p < raw.shape[1])
    return FoldedSync(
        qualified, score, shifted, held, held_control, rank, coarse, cfo, phase, skew, predictions
    )
