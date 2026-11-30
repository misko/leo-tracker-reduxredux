"""Waveform primitives shared with the narrowband replay.

Primary signals: Humphreys et al. (2022), Qin et al. (2026).
"""

from math import gcd

import numpy as np
from scipy import signal

SPACING = 234_375
RATE = 60_000_000
SLOT = 264
TRIM = 12


def pn15():
    bits = np.zeros(32767, dtype=np.uint8)
    bits[:15] = [int(v) for v in "000000100000010"]
    for i in range(15, len(bits)):
        bits[i] = bits[i - 14] ^ bits[i - 15]
    return bits


def resource_phase(bins, pn):
    ordinal = bins + np.where(bins < 0, 512, 508)
    d = 1020 * (2 - 17) + ordinal
    turns = (2 * pn[(d + 16327) % 32767] + (1 ^ pn[(d + 16320) % 32767]) + 1) % 4
    return (1j) ** turns


def project(v, rate, out, width, shift=0):
    """Project an IQ section onto the folding grid, aligned to its first input sample."""
    g = gcd(rate, out)
    up, down = out // g, rate // g
    taps = signal.firwin(
        48 * max(up, down) + 1, width / 2, fs=rate * up, window=("kaiser", 8.6)
    ).astype("float32")
    if shift:
        v = v * np.exp(-2j * np.pi * shift * np.arange(v.shape[-1]) / rate).astype("complex64")
    return signal.resample_poly(v, up, down, axis=-1, window=taps).astype("complex64")


def convert(values, rate, shift, bandwidth):
    """Mix from input center to the requested grid center; digitally reject other bands."""
    shared = gcd(rate, RATE)
    up, down = RATE // shared, rate // shared
    if bandwidth <= 0 or bandwidth > min(rate, RATE):
        raise ValueError("usable bandwidth must fit source rate and processing rate")
    if abs(shift) + bandwidth / 2 > rate / 2 + 1:
        raise ValueError("requested band extends outside source IQ")
    if up > 10000 or down > 10000:
        raise ValueError("input sample rate requires an impractically large rational resampler")
    mixed = (values * np.exp(-2j * np.pi * shift / rate * np.arange(len(values)))).astype(
        "complex64"
    )
    # Cutoff is the nominal passband edge. The resource mask below adds a guard for filter roll-off.
    if up == down and bandwidth == rate:
        return mixed
    taps = signal.firwin(
        48 * max(up, down) + 1, bandwidth / 2, fs=rate * up, window=("kaiser", 8.6)
    )
    if up == down:
        return signal.oaconvolve(mixed, taps.astype("float32"), mode="same")
    return signal.resample_poly(mixed, up, down, window=taps.astype("float32"))


def sync_templates(sss, center_bin, bandwidth):
    inc = int("C1B5D191024D3DC3F8EC52FAA16F3958", 16)
    steps = np.array([2 * ((inc >> i) & 1) - 1 for i in range(128)])
    k = np.arange(-32, 1024)
    pss = np.exp(1j * np.pi * ((k < 128) - 0.25 - np.cumsum(steps)[k % 128] / 2))
    sec = np.fft.ifft(sss)
    joined = np.r_[np.zeros(480), pss, sec[-32:], sec, np.zeros(480)]
    filtered = convert(joined, 240_000_000, center_bin * SPACING, bandwidth)
    return [filtered[120 + j * SLOT + TRIM : 120 + (j + 1) * SLOT - TRIM] for j in (0, 1)]


def refine(iq, templates, start, cfo, step):
    best = None
    for offset in range(-3, 4):
        left = start + offset + TRIM
        if left < 0:
            continue
        parts = [
            iq[left + j * SLOT : left + j * SLOT + len(ref)] for j, ref in enumerate(templates)
        ]
        if any(len(v) != len(t) for v, t in zip(parts, templates, strict=True)):
            continue
        product = [
            v * t.conj() / max(np.linalg.norm(v) * np.linalg.norm(t), 1e-20)
            for v, t in zip(parts, templates, strict=True)
        ]
        for f in np.linspace(cfo - step, cfo + step, 31):
            rot = np.exp(-2j * np.pi * f * np.arange(len(product[0])) / RATE)
            scores = [float(abs(np.dot(prod, rot))) for prod in product]
            if best is None or sum(scores) > best[0]:
                best = (sum(scores), start + offset, float(f), scores)
    return best
