"""Look for OFDM payload at an existing clock prediction using its cyclic prefix."""

import numpy as np

from leo.analysis.starlink.interior_waveform import RATE, SLOT, SPACING

FFT = RATE // SPACING
PHASE_OFFSETS = (0, 37, 77, 117, 157, 197)
SYMBOLS = np.arange(12, 284, dtype=int)
# Seven copy pairs measured on the public waveform, outside the first codeword.
OFFSETS = np.arange(5, 12, dtype=int)
T_THRESHOLD = 4.0
_BLOCK = 8
_PERMUTATION = np.random.default_rng(16723).permutation(len(SYMBOLS) // _BLOCK)


def measure(iq, start, cfo, center_bin, *, period=80000.0, lag=FFT):
    """Score six cyclic phases identically; each uses two disjoint groups of symbol blocks.

    The statistic detects a payload symbol lattice at the predicted phase and CFO.
    A displacement of a whole OFDM symbol can share that lattice. This measurement
    alone cannot resolve a frame boundary or transmitter identity.
    """
    if not np.isfinite((start, cfo, center_bin, period)).all() or period <= 0:
        raise ValueError("Expected finite timing, frequency and a positive clock period")
    if not isinstance(lag, (int, np.integer)) or lag <= 0:
        raise ValueError("Expected a positive integer sample lag")
    idx = np.rint(start + SYMBOLS * SLOT * (period / 80000.0)).astype(np.int64)
    positions = idx[:, None, None] + np.asarray(PHASE_OFFSETS)[None, :, None] + OFFSETS
    if positions.min() < 0 or positions.max() + lag >= len(iq):
        return None
    first, last = iq[positions], iq[positions + lag]
    phase = np.exp(-2j * np.pi * (cfo / RATE - center_bin / FFT) * lag)
    rotated = phase * (last * first.conj()).sum(axis=2)
    energy = (abs(first) ** 2 + abs(last) ** 2).sum(axis=2)
    complex_corr = np.divide(2 * rotated, energy, out=np.zeros_like(rotated), where=energy > 0)
    correlation = complex_corr.real
    contrast = np.empty_like(correlation)
    for arm in range(len(PHASE_OFFSETS)):
        contrast[:, arm] = correlation[:, arm] - np.median(
            np.delete(correlation, arm, axis=1), axis=1
        )
    blocks = contrast.reshape(-1, _BLOCK, len(PHASE_OFFSETS)).mean(axis=1)
    halves = blocks[_PERMUTATION].reshape(2, -1, len(PHASE_OFFSETS))
    average = halves.mean(axis=1)
    se = halves.std(axis=1, ddof=1) / np.sqrt(halves.shape[1])
    t = np.divide(average, se, out=np.zeros_like(average), where=se > 0)
    null = complex_corr[:, 1:]
    physical = complex_corr[:, 0] - np.median(null.real, axis=1) - 1j * np.median(null.imag, axis=1)
    banks = physical.reshape(-1, _BLOCK).mean(axis=1)[_PERMUTATION].reshape(2, -1).mean(axis=1)
    hz_per_radian = RATE / (2 * np.pi * lag)
    return dict(
        correlation=correlation.mean(axis=0),
        weakest_t=t.min(axis=0),
        positive=(t > T_THRESHOLD).all(axis=0),
        residual_hz=float(np.angle(banks.mean()) * hz_per_radian),
        half_delta_hz=float(abs(np.angle(banks[0] * banks[1].conj())) * hz_per_radian),
    )
