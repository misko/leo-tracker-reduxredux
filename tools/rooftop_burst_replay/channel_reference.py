"""Use the two known preambles to estimate the per-frame channel before reading data tones."""

from functools import lru_cache

import numpy as np

from leo.analysis.starlink.interior_waveform import RATE, SLOT, TRIM, sync_templates
from tools.rooftop_burst_replay.payload import HALF_WIDTH, fields

# isort: split
# The frozen field module loads the common FFT-bin and timing definitions.
from layout_probe import DATA, PHASES, SPACING, SSS, T  # noqa: E402
from payload_fractional import IQWindows  # noqa: E402

FIRST_OFFSET = int(T[0, 0]) - SLOT
LAST_OFFSET = int(T.max())
# Both endpoints are inclusive, as in the established receiver's fractional clipping guard.
FRACTIONAL_APERTURE = (FIRST_OFFSET - HALF_WIDTH, LAST_OFFSET + HALF_WIDTH)
SELECTED_MODE = "joint-129"


def smooth(channel, available, radius, exclude_center=False):
    """Average on contiguous observed carriers, shortening the window at band edges and nulls."""
    result = np.zeros_like(channel)
    idx = np.flatnonzero(available)
    for run in np.split(idx, np.flatnonzero(np.diff(idx) != 1) + 1):
        if not len(run):
            continue
        part = channel[run]
        csum = np.r_[np.zeros(1, dtype=part.dtype), np.cumsum(part)]
        n = np.arange(len(part))
        lo, hi = np.maximum(n - radius, 0), np.minimum(n + radius + 1, len(part))
        total = csum[hi] - csum[lo]
        if exclude_center:
            total -= part
        result[run] = total / np.maximum(hi - lo - int(exclude_center), 1)
    return result


@lru_cache(maxsize=32)
def reference(center, width):
    floor = int(np.floor(center))
    physical = floor + np.arange(-128, 128)
    times = np.vstack((T[0] - SLOT, T))
    rotation = np.exp(2j * np.pi * center * SPACING * times[:, :1] / RATE)
    fraction = np.exp(2j * np.pi * (center - floor) * np.arange(256) / 256)
    pss = sync_templates(SSS, center, width)[0]
    cut = TRIM - times[0, 0]
    known = np.zeros(256, dtype=complex)
    known[cut : cut + len(pss)] = pss
    active = np.zeros(256, dtype=bool)
    active[cut : cut + len(pss)] = True
    ps = np.fft.fft(known * fraction)[(physical - floor) % 256]
    ps /= np.sqrt(np.mean(abs(ps) ** 2))
    return times, physical, fraction * rotation, ps, active


def grids(iq, start, cfo, arc, *, include_pss=True):
    first_offset = FIRST_OFFSET if include_pss else int(T.min())
    if isinstance(iq, np.ndarray) and int(start) == start:
        start = int(start)
        lo, hi = first_offset, LAST_OFFSET
    else:
        if isinstance(iq, np.ndarray):
            iq = IQWindows(iq)
        lo, hi = first_offset - HALF_WIDTH, LAST_OFFSET + HALF_WIDTH
    if start + lo < 0 or start + hi >= len(iq):
        raise ValueError("joint-preamble aperture crosses the capture boundary")
    times, physical, rotation, ps, active = reference(arc.center_bin, arc.width)
    if not include_pss:
        times = times[1:]
        rotation = rotation[1:]
    local = np.exp(-2j * np.pi * cfo * times / RATE)
    wave = iq[start + times] * rotation * local
    if include_pss:
        wave[0] *= active
    grid = np.fft.fft(wave)[:, (physical - physical[128]) % 256]
    mapped = (DATA - physical[0]) % 256
    valid = arc.covered(physical, cfo) & (abs(SSS[physical % 1024]) > 0)
    h_s = grid[-3] * SSS[physical % 1024].conj()
    pss_measured = grid[0] if include_pss else None
    return h_s, pss_measured, ps, grid[-2:, mapped] / PHASES, mapped, valid


def channel_products(parts, mode):
    h_s, pss_measured, ps, data, indices, valid = parts
    name, width = mode.split("-")
    width = int(width)
    if width <= 0 or width % 2 == 0:
        raise ValueError("expected a positive odd smoothing width")
    radius = width // 2
    h = smooth(h_s, valid, radius)
    if name == "joint":
        # The PSS spectrum varies in amplitude. A complex gain absorbs its unknown
        # frame phase/strength relative to SSS. Accumulate weighted cross-products
        # across the neighborhood; dividing by a weak individual PSS tone amplifies noise.
        pred = (h * ps)[valid]
        scale = np.vdot(pred, pss_measured[valid]) / max(np.vdot(pred, pred).real, 1e-20)
        p = scale * ps
        cross = smooth(pss_measured * p.conj(), valid, radius)
        energy = smooth(abs(p) ** 2, valid, radius)
        h = (h + cross) / (1.0 + energy)
    elif name != "sss":
        raise ValueError("expected SSS-only or joint reference")
    return data * h[indices].conj()


def products(iq, start, cfo, arc, mode=SELECTED_MODE):
    """Return target/following-symbol products. Zero denotes unobserved resources."""
    grid = grids(iq, start, cfo, arc, include_pss=mode.startswith("joint-"))
    return masked_products(grid, arc.covered(fields.DATA, cfo), mode)


def masked_products(grid, mask, mode=SELECTED_MODE):
    """Read an already computed grid while keeping the specified physical aperture."""
    result = channel_products(grid, mode)
    result[:, ~mask] = 0
    return result
