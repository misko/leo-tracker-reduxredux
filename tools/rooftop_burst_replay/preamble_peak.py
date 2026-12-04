"""Local two-preamble peak measurements independent of the across-frame model."""

import numpy as np

from . import sync

DELAY_EIGHTHS = np.arange(-12, 13)
FREQUENCY_OFFSETS_HZ = np.arange(-80_000, 80_001, 2000)


def observe(iq, sample, shift, lag, templates, frequencies, rotation):
    """Maximize unconstrained joint PSS+SSS correlation over independent local time and CFO."""
    for displacement in dict.fromkeys((shift, -shift)):
        eighths = (sample + displacement) * sync.UPSAMPLE + DELAY_EIGHTHS
        if eighths[0] // 8 + sync.TRIM - sync.HALF_WIDTH < 0 or eighths[
            -1
        ] // 8 + sync.TRIM + lag + len(templates[0]) + sync.HALF_WIDTH > len(iq):
            continue
        powers = sync.powers(
            iq, eighths, lag, templates, lambda x: x.astype("complex64") @ rotation
        )
        total = powers.sum(axis=0)
        ix, j = np.unravel_index(total.argmax(), total.shape)
        return dict(
            start_sample=float(eighths[ix] / 8),
            cfo_hz=int(frequencies[j]),
            score=float(total[ix, j]),
            pss=float(powers[0, ix, j]),
            sss=float(powers[1, ix, j]),
            strict=bool(min(powers[:, ix, j]) >= 0.25 and total[ix, j] >= 0.70),
            edge=bool(ix in (0, len(eighths) - 1) or j in (0, len(frequencies) - 1)),
        )
    return None
