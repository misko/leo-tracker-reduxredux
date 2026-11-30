"""Read signed spacecraft ID and X measurements on a verified first-record layout."""

import numpy as np

from tools.rooftop_burst_replay.payload import fields

# isort: split
# The shared payload reader supplies the published resource layout and descrambler.
from layout_probe import BASE, PN  # noqa: E402

LAYOUT = 24
ID_OFFSETS = np.arange(11, 27)
X_OFFSETS = fields.AXES[0]


def field_soft(products, available, unit=True):
    """Positive favors zero. Use signed phase cosine or the matched-filter real component."""
    out = {}
    for key, offsets in (("id", ID_OFFSETS), ("x", X_OFFSETS)):
        payload = 8 * LAYOUT + offsets
        sites = BASE + payload
        phasors = products[..., sites]
        amp = abs(phasors)
        sign = 1 - 2 * PN[(21465 + (payload ^ 7)) % 32767].astype(int)
        projected = -phasors.real * sign
        if unit:
            projected = projected / np.maximum(amp, 1e-20)
        out[key] = np.where(available[sites] & (amp > 1e-20), projected, np.nan)
    return out
