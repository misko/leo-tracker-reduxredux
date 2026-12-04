"""Use independent first-record marker signs to propose a Code 5 directory length."""

import numpy as np

from leo.analysis.starlink.interior_waveform import resource_phase
from tools.rooftop_burst_replay.field_soft import BASE, PN, RECORD_OFFSETS, record_soft

# isort: split
from marker_replay import DATA, HOLD, KNOWN, LENGTHS, TRAIN  # noqa: E402

MARKERS = np.r_[TRAIN, HOLD]
SPLIT = np.arange(len(MARKERS)) % 2 == 0
PAYLOAD = 8 * np.array(LENGTHS)[:, None] + MARKERS
SITES = BASE + PAYLOAD
SCRAMBLED_ONES = KNOWN[MARKERS].astype(bool) ^ PN[(21465 + (PAYLOAD ^ 7)) % len(PN)].astype(bool)
MIN_SIGNS = 4
# channel_reference.products uses the symbol-2 PN reference for both FFTs.
# The published PN advances by 1,020 positions for each OFDM symbol.
FOLLOWING_CORRECTION = resource_phase(DATA, PN) / resource_phase(DATA, np.roll(PN, -1020))
ARMS = (
    "target",
    "following_symbol",
    "minus2",
    "plus2",
    "inverted",
    "displaced_342us",
    "displaced_620us",
)


def _markers(grid, available, shift=0, inverted=False):
    sites = SITES + shift
    measured = grid[sites].real
    valid = available[sites] & np.isfinite(measured) & (measured != 0)
    correct = valid & (((measured > 0) ^ inverted) == SCRAMBLED_ONES)
    n1 = valid[:, SPLIT].sum(axis=1)
    ok1 = correct[:, SPLIT].sum(axis=1)
    n2 = valid[:, ~SPLIT].sum(axis=1)
    ok2 = correct[:, ~SPLIT].sum(axis=1)
    discovery = (n1 >= MIN_SIGNS) & (n1 == ok1)
    confirmed = discovery & (n2 >= MIN_SIGNS) & (n2 == ok2)
    return dict(
        discovery_lengths=[d for d, yes in zip(LENGTHS, discovery, strict=True) if yes],
        confirmed_lengths=[d for d, yes in zip(LENGTHS, confirmed, strict=True) if yes],
        counts={
            str(d): [int(n1[i]), int(ok1[i]), int(n2[i]), int(ok2[i])]
            for i, d in enumerate(LENGTHS)
        },
    )


def _pack(values, covered):
    observed = np.isfinite(values)
    # A zero projection conveys no preferred sign; retain it as a tied score.
    return dict(
        covered_bits=int(covered.sum()),
        coverage_lsb0=hex(sum(1 << int(i) for i in np.flatnonzero(covered))),
        observed_bits=int(observed.sum()),
        mask_lsb0=hex(sum(1 << int(i) for i in np.flatnonzero(observed))),
        hard_lsb0=hex(sum(1 << int(i) for i in np.flatnonzero(observed & (values < 0)))),
        score_lsb_first=[float(v) if ok else None for v, ok in zip(values, observed, strict=True)],
    )


def assess(four, available):
    """Return JSON-ready conditional field evidence from native joint-preamble products.

    Rows are the target, following OFDM symbol, and two displaced apertures at the target
    symbol. Missing time controls force abstention. All eight published layouts receive
    the same marker search on every available arm, independently of ID or coordinate data.
    A complete observed mask alone does not verify a coordinate word.
    """
    four = np.asarray(four)
    available = np.asarray(available, dtype=bool)
    if four.ndim != 2 or four.shape[0] not in (2, 3, 4) or four.shape[1] != len(DATA):
        raise ValueError("expected target and following symbol, plus up to two time controls")
    if available.shape != (len(DATA),):
        raise ValueError("expected one Boolean coverage flag per physical data carrier")
    target = four[0]
    placements = {
        "target": _markers(target, available),
        "following_symbol": _markers(four[1] * FOLLOWING_CORRECTION, available),
        "minus2": _markers(target, available, shift=-2),
        "plus2": _markers(target, available, shift=2),
        "inverted": _markers(target, available, inverted=True),
    }
    for name, row in zip(ARMS[5:], four[2:], strict=False):
        placements[name] = _markers(row, available)
    confirmed = placements["target"]["confirmed_lengths"]
    directory_bytes = None
    fields = {}
    if len(four) < 4:
        status = "insufficient_controls"
    elif not confirmed:
        status = "no_marker_support"
    elif len(confirmed) > 1:
        status = "ambiguous"
    elif any(
        min(info["counts"][str(confirmed[0])][::2]) < MIN_SIGNS
        for name, info in placements.items()
        if name != "target"
    ):
        status = "insufficient_controls"
    elif any(
        confirmed[0] in info["confirmed_lengths"]
        for name, info in placements.items()
        if name != "target"
    ):
        status = "control_collision"
    else:
        status = "marker_candidate"
        directory_bytes = confirmed[0]
        values = record_soft(target, available, directory_bytes=directory_bytes)
        fields = {
            key: _pack(score, available[BASE + 8 * directory_bytes + RECORD_OFFSETS[key]])
            for key, score in values.items()
        }
    return dict(
        status=status, directory_bytes=directory_bytes, placements=placements, fields=fields
    )
