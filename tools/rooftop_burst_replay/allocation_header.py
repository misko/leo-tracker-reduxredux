"""Recover later four-byte header blocks with disjoint convolutional-generator checks."""

from functools import lru_cache

import numpy as np
from scipy.stats import binom

from . import channel_reference as channel
from .field_soft import PN

COUNTS = tuple(range(2, 9))
STARTS = np.array([228 + 2048 * count for count in COUNTS])
SYMBOLS = 2 + STARTS // 1004
OBSERVED_SYMBOLS = np.column_stack((SYMBOLS, SYMBOLS + 1)).ravel()
GENERATORS = (109, 83, 95)
TIME_PLACEMENTS = ("target", "displaced_342us", "displaced_620us")
ARMS = ("target", "following_symbol", "plus2", "minus2", "inverted")
THRESHOLD = 0.001 / len(COUNTS)
MIN_WITNESS = 24
BITS = np.arange(64)
LEFT = BITS >> 1
RIGHT = LEFT + 32
EDGE = (np.arange(64)[:, None] << 1) | np.arange(2)
# The header inventory and the receiver's PN reference differ by pi. The sign
# conversion is fixed from a public calibration epoch excluded from validation.
SIGNS = np.array(
    [
        [[(1 if (int(edge) & gen).bit_count() % 2 else -1) for gen in GENERATORS] for edge in pair]
        for pair in EDGE
    ],
    dtype=np.int8,
)
BRANCH = SIGNS[LEFT, BITS & 1].T
# Small finite table avoids repeated binomial distribution evaluations.
TAIL = binom.sf(np.arange(39)[None, :] - 1, np.arange(39)[:, None], 0.5)


def project(z, fitted):
    """Project all streams onto the phase axis established by the training streams."""
    tones = z[:, fitted]
    magnitude = abs(tones)
    axis = np.sum(
        np.divide(tones**2, magnitude, out=np.zeros_like(tones), where=magnitude > 0), axis=1
    )
    return (z * np.exp(-0.5j * np.angle(axis))[:, None, None]).real


def decode(values, visible, witness):
    """Fit two streams and test the third, without using it to choose phase or bits."""
    n = len(values)
    mask = visible.reshape(38, 3)
    fitted = mask.copy()
    fitted[:, witness] = False
    z = values.reshape(n, 38, 3)
    real = project(z, fitted)
    train = np.where(fitted, real, 0)
    metric = np.full((n, 64), -np.inf)
    metric[:, 0] = 0
    prev = np.empty((38, n, 64), bool)
    for j in range(38):
        # All generators include the highest memory bit. Right-predecessor
        # scores have opposite signs to the same destination's left predecessor.
        increment = train[:, j] @ BRANCH
        left, right = metric[:, LEFT] + increment, metric[:, RIGHT] - increment
        prev[j] = right > left
        metric = np.maximum(left, right)
    idx, state = np.arange(n), np.zeros(n, int)
    bits = np.empty((n, 38), np.uint8)
    for j in reversed(range(38)):
        bits[:, j] = state & 1
        state = (state >> 1) + 32 * prev[j, idx, state]
    # Starting and ending in state zero enforces the six termination bits.
    state.fill(0)
    held = np.zeros((n, 38))
    for j in range(38):
        if mask[j, witness]:
            held[:, j] = real[:, j, witness] * SIGNS[state, bits[:, j], witness]
        state = ((state << 1) | bits[:, j]) & 63
    agree, tested = (held > 0).sum(axis=1), (held != 0).sum(axis=1)
    return np.packbits(bits[:, :32], axis=1, bitorder="little"), agree, tested


@lru_cache(maxsize=16)
def basis(center):
    times = channel.T[1] + (OBSERVED_SYMBOLS[:, None] - 2) * 264
    floor = int(np.floor(center))
    bins = (channel.DATA - floor) % 256
    rotation = np.exp(2j * np.pi * center * channel.SPACING * times[:, :1] / channel.RATE)
    rotation = rotation * np.exp(2j * np.pi * (center - floor) * np.arange(256) / 256)
    ordinal = channel.DATA + np.where(channel.DATA < 0, 512, 508)
    d = 1020 * (OBSERVED_SYMBOLS[:, None] - 17) + ordinal
    phase = 1j ** (
        (2 * PN[(d + 16327) % 32767].astype(int) + (1 ^ PN[(d + 16320) % 32767]) + 1) % 4
    )
    return times, bins, rotation, phase


def read_grid(iq, start, cfo, arc, columns):
    """Read only guarded data tones using the measured timing and joint preambles."""
    parts = channel.grids(iq, start, cfo, arc)
    ones = np.ones_like(parts[3][:1])
    gain = channel.channel_products((*parts[:3], ones, *parts[4:]), channel.SELECTED_MODE)[
        0, columns
    ]
    times, bins, rotation, phase = basis(arc.center_bin)
    data = np.fft.fft(
        iq[start + times] * rotation * np.exp(-2j * np.pi * cfo * times / channel.RATE)
    )
    return data[:, bins[columns]] / phase[:, columns] * gain


def screen(grids, visible):
    """Screen all time placements in a batch with the same passband mask."""
    calls = [{} for _ in grids]
    columns = np.flatnonzero(visible)
    for i, count in enumerate(COUNTS):
        for arm, shift in zip(ARMS, (0, 0, 2, -2, 0), strict=True):
            sites = STARTS[i] % 1004 + shift + np.arange(2)[:, None] * 114 + np.arange(114)
            block = int(visible[sites].sum(axis=1).argmax())
            sites = sites[block]
            mask = visible[sites]
            if mask[2::3].sum() < MIN_WITNESS:
                continue
            indices = np.minimum(np.searchsorted(columns, sites), len(columns) - 1)
            values = grids[:, 2 * i + int(arm == "following_symbol")][:, indices]
            if arm == "inverted":
                values = -values
            words, agree, tested = decode(values, mask, 2)
            selected = np.flatnonzero((tested >= MIN_WITNESS) & (TAIL[tested, agree] <= THRESHOLD))
            if not len(selected):
                continue
            reciprocal = [decode(values[selected], mask, w) for w in (0, 1)]
            for j, row in enumerate(selected):
                primary = words[row].tobytes()
                checks = []
                for other, hits, total in reciprocal:
                    checks.append(
                        dict(
                            agree=int(hits[j]),
                            tested=int(total[j]),
                            same_word=other[j].tobytes() == primary,
                        )
                    )
                checks.append(dict(agree=int(agree[row]), tested=int(tested[row]), same_word=True))
                unanimous = all(
                    c["same_word"]
                    and c["tested"] >= MIN_WITNESS
                    and TAIL[c["tested"], c["agree"]] <= THRESHOLD
                    for c in checks
                )
                calls[row].setdefault(arm, []).append(
                    dict(
                        code5_count=count,
                        header_block=block,
                        wire_bytes_hex=primary.hex(),
                        witnesses=checks,
                        all_three=bool(unanimous),
                    )
                )
    return calls
