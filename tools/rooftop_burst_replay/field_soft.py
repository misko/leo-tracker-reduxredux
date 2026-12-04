"""Read signed spacecraft ID and X measurements on a verified first-record layout."""

import numpy as np

from tools.rooftop_burst_replay.payload import fields

# isort: split
# The shared payload reader supplies the published resource layout and descrambler.
from layout_probe import BASE, LENGTHS, PN  # noqa: E402

LAYOUT = 24
ID_OFFSETS = np.arange(11, 27)
X_OFFSETS = fields.AXES[0]
RECORD_OFFSETS = dict(id=ID_OFFSETS, x=X_OFFSETS, y=fields.AXES[1], z=fields.AXES[2])


def _measure(products, available, offsets_by_name, unit, directory_bytes):
    out = {}
    for key, offsets in offsets_by_name.items():
        payload = 8 * directory_bytes + offsets
        sites = BASE + payload
        phasors = products[..., sites]
        amp = abs(phasors)
        sign = 1 - 2 * PN[(21465 + (payload ^ 7)) % 32767].astype(int)
        projected = -phasors.real * sign
        if unit:
            projected = projected / np.maximum(amp, 1e-20)
        out[key] = np.where(available[sites] & (amp > 1e-20), projected, np.nan)
    return out


def field_soft(products, available, unit=True):
    """Positive favors zero. Use signed phase cosine or the matched-filter real component."""
    return _measure(products, available, {"id": ID_OFFSETS, "x": X_OFFSETS}, unit, LAYOUT)


def record_soft(products, available, *, bounded=True, directory_bytes=LAYOUT):
    """Measure ID and all three coordinates in LSB-first order at a candidate directory.

    Positive favors zero. NaN means that the carrier was missing or had zero energy.
    The magnitude is receiver evidence, not a calibrated probability.
    """
    if directory_bytes not in LENGTHS:
        raise ValueError("unsupported Code 5 directory length")
    directory_bytes = int(directory_bytes)
    available = np.asarray(available, dtype=bool)
    cosine = _measure(products, available, RECORD_OFFSETS, True, directory_bytes)
    if not bounded or not available.any():
        return cosine
    magnitude = np.abs(products)
    scale = np.median(magnitude[..., available], axis=-1, keepdims=True)
    return {
        key: signs
        * np.minimum(
            2.0,
            magnitude[..., BASE + 8 * directory_bytes + RECORD_OFFSETS[key]]
            / np.maximum(scale, 1e-20),
        )
        for key, signs in cosine.items()
    }
