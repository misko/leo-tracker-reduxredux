"""Conditional coordinate bits from a single measured 10 MS/s interior visit.

The PSS/SSS span and the data symbol are from the same visit. Polarity and
directory length remain unresolved; the result is a pair of bit hypotheses.
"""

from functools import lru_cache

import numpy as np
from scipy.signal import find_peaks

from leo.analysis.starlink.interior_waveform import (
    RATE,
    SLOT,
    SPACING,
    TRIM,
    convert,
    pn15,
    refine,
    resource_phase,
    sync_templates,
)

SOURCE_RATE = 10_000_000
WIDTH = 8_000_000
# UT sssVec.mat, SHA-256 d1e35826279baf0fc3e5a6fa3d34e5a83dd525956132ad9cecdb2af48450f982.
# Each two-bit integer is a quarter turn, least-significant pair first.
_PHASES = (
    "308005c08d902b8e21f562f39a906e9bafe56797912f855e171be9807e7f1e6a"
    "02d02c348051632c7249d4214b54e8f2d69234f1b26fde1bb7d5403f963aa464"
    "8c4fc3fd31e52ce8bff529261e4ac2490cb44cf449e4d76af62f1274a2abc532"
    "d29897271937b6f9bd46fc2944d760c0253abe0e016fc4db90f547b39d80653f80"
    "3080ae80256a2b9021e4887fca3f9a9004a48fc56b31314fec7d357f8f2a14800"
    "1c084d02a5e23b1626ada85beb4ab4bc4747a54fdb2f9289a7f112a9fc0a59024"
    "a483c561f132c5441b9f7fe5bf9ea00dcc8e1ae97d01d5046a1ad00b1e2d4bc2"
    "b473b4fc5efbe4f0405b9f19460956ed4d62288f95943a9b4e06d565d50b"
)


@lru_cache(maxsize=3)
def axis_model(axis):
    idx = "XYZ".index(axis)
    center = 26.5 + 64 * idx
    packed = np.frombuffer(bytes.fromhex(_PHASES), dtype=np.uint8)
    q = (packed[:, None] >> (2 * np.arange(4))) & 3
    sss = (1j ** q.ravel()).astype(np.complex64)
    sss[[0, 1, 1022, 1023]] = 0
    refs = sync_templates(sss, center, WIDTH)
    return center, sss, refs, pn15()


def coordinate_symbol_products(iq, start, cfo, axis):
    """Equalized first and following data symbols, indexed by coordinate bit."""
    center, sss, _, pn = axis_model(axis)
    bit_numbers = np.arange(30, 64)
    bins = np.arange(int(center - 16.5), int(center + 16.5) + 1)
    offsets = (bins - center) * SPACING
    usable = abs(offsets + cfo) <= WIDTH / 2 - 100_000
    bins, bit_numbers, offsets = bins[usable], bit_numbers[usable], offsets[usable]
    # Centers are half-integral. A direct partial DFT avoids rounding a tone
    # into the next bin; the time origin fixes the symbol-to-symbol LO phase.
    spectra = []
    for slot in (1, 2, 3):
        t = slot * SLOT + 8 + np.arange(256)
        voltages = iq[start + t] * np.exp(-2j * np.pi * cfo * t / RATE)
        volts = voltages * np.exp(2j * np.pi * center * SPACING * (slot * SLOT + 8) / RATE)
        spectra.append(np.exp(-2j * np.pi * offsets[:, None] * np.arange(256) / RATE) @ volts)
    factors = np.conj(spectra[0]) * sss[bins % 1024] / resource_phase(bins, pn)
    record_bits = 24 * 8 + 60 + 64 * "XYZ".index(axis) + bit_numbers
    scrambling = pn[(21465 + (record_bits ^ 7)) % 32767]
    return bit_numbers, spectra[1] * factors, spectra[2] * factors, scrambling


def _extract(iq, start, cfo, axis):
    return decode_coordinate_products(*coordinate_symbol_products(iq, start, cfo, axis))


def decode_coordinate_products(bit_numbers, data, comparison, scrambling):
    def decision(data):
        unit = data / np.maximum(abs(data), 1e-20)
        angle = np.mean(unit**2)
        return abs(angle), (data * np.exp(-0.5j * np.angle(angle))).real < 0

    strength, signs = decision(data)
    control, _ = decision(comparison)
    if strength < 0.70 or strength <= control:
        return None
    bits = signs ^ scrambling
    mask = sum(1 << int(bit) for bit in bit_numbers)
    value = sum(int(v) << int(bit) for bit, v in zip(bit_numbers, bits, strict=True))
    return dict(
        mask_hex=f"{mask:016x}",
        polarity_hypotheses_hex=[f"{value:016x}", f"{value ^ mask:016x}"],
        measured_bits=len(bits),
        bpsk_concentration=float(strength),
        next_symbol_control=float(control),
    )


def probe_visit(samples, axis):
    """Search the selected receiver of one visit; scores are diagnostic."""
    _, _, refs, _ = axis_model(axis)
    raw = samples[:, 0].astype(np.float32) + 1j * samples[:, 1].astype(np.float32)
    refs10 = [r[::6] / np.linalg.norm(r[::6]) for r in refs]
    length = len(refs10[0])
    energy = np.r_[0.0, np.cumsum(abs(raw) ** 2, dtype=np.float64)]
    norm = np.sqrt(np.maximum(energy[length:] - energy[:-length], 1e-20))
    delta = 44
    best = np.zeros(len(norm) - delta, np.float32)
    trial_cfo = np.zeros_like(best)
    for cfo in range(-300_000, 300_001, 100_000):
        rot = np.exp(2j * np.pi * cfo * np.arange(length) / SOURCE_RATE).astype(np.complex64)
        a, b = (abs(np.correlate(raw, r * rot, "valid")) / norm for r in refs10)
        score = a[:-delta] + b[delta:]
        trial_cfo[score > best] = cfo
        np.maximum(best, score, out=best)
    peaks, _ = find_peaks(best, height=1.4, distance=88)
    epochs = []
    for ix in peaks:
        # Require a second independent maximum along the same local frame clock.
        dt = abs(peaks - ix)
        cycles = np.rint(dt * 750 / SOURCE_RATE)
        witness = (
            (cycles >= 1)
            & (abs(dt - cycles * SOURCE_RATE / 750) <= 5)
            & (abs(trial_cfo[peaks] - trial_cfo[ix]) <= 100_000)
        )
        if not witness.any() or ix < 40 or ix + 250 > len(raw):
            continue
        lo = ix - 40
        iq = convert(raw[lo : ix + 250], SOURCE_RATE, 0, WIDTH)
        _, origin, tuned_cfo, _ = refine(iq, refs, 40 * 6 - TRIM, float(trial_cfo[ix]), 100_000)
        fields = _extract(iq, origin, tuned_cfo, axis)
        if fields is not None:
            epochs.append(
                dict(
                    sample_offset=lo + origin / 6,
                    cfo_hz=tuned_cfo,
                    joint_sync_score=float(best[ix]),
                    **fields,
                )
            )
    return dict(
        max_joint_sync=float(best.max()),
        threshold_crossings=len(peaks),
        coordinate_candidates=epochs,
    )
