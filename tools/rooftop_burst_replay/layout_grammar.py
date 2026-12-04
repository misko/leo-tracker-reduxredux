"""Infer candidate first-record layouts from one guarded OFDM symbol on odd carrier indices."""

from functools import cache

import numpy as np
from scipy.special import logsumexp

from tools.rooftop_burst_replay import field_soft, layout_evidence, layout_signature

LENGTHS = layout_signature.LENGTHS
PRIMARY_PARITY = 1
MIN_SCORE = 9
MIN_MARGIN = 3
# Exclusive holdout tests on native rooftop signs supported these field/length pairings.
# Other lengths can provide structural evidence without a native coordinate or ID witness.
WITNESSES = {32: ("id", "x"), 36: ("id",), 40: ("id",)}
EXPONENTS = np.arange(-30, 23)
RADIUS_M = 7_450_000.0
LOW = np.exp2(EXPONENTS)
MASS = (np.minimum(2 * LOW, RADIUS_M) - LOW) / RADIUS_M
MASS[0] += LOW[0] / RADIUS_M
EXP_SIGNS = 2 * (((EXPONENTS[:, None] + 1023) >> np.arange(11)) & 1) - 1
# Frozen directory-footer signs in transmitted LSB-first order from 313 development
# epochs. A dot denotes a variable or unknown bit. The final CRC24 is never a pilot.
FOOTERS = {
    20: "00010000101000001111111111111111",
    24: "00000001.......000001111",
    32: "0001.......00000111111111111111111111111",
    36: "00000001.......00000111111111111",
    40: "0001.......00000",
    48: "00000001.......0000011111111111111111111",
    52: "0001.......0000011111111",
    60: "................................................",
}


def template(length):
    known = np.full(8 * length, -1, dtype=np.int8)
    known[:8] = np.unpackbits(np.array([length], dtype="u1"), bitorder="little")
    pos = 2
    for entry in range(layout_evidence.LENGTHS.index(length) + 2):
        tag = bytes.fromhex("01f00f") if entry % 2 == 0 else bytes.fromhex("1000ff60")
        known[8 * pos : 8 * (pos + len(tag))] = np.unpackbits(
            np.frombuffer(tag, dtype="u1"), bitorder="little"
        )
        pos += len(tag)
        if entry % 2 == 0:
            known[8 * pos : 8 * pos + 4] = (0, 1, 1, 0)
        pos += 2
    known[8 * pos : -24] = [-1 if c == "." else int(c) for c in FOOTERS[length]]
    return known


def project(four, allowed):
    """Bound the log-odds amplitude using the median of allowed odd resources per symbol."""
    four = np.asarray(four)
    allowed = np.asarray(allowed, bool)
    if four.shape != (4, len(layout_evidence.DATA)) or allowed.shape != (four.shape[-1],):
        raise ValueError("expected four resource grids and one coverage mask")
    mags = abs(four)
    out = np.zeros(four.shape, np.float32)
    odd = (np.arange(len(allowed)) % 2) == PRIMARY_PARITY
    for i in range(4):
        ok = allowed & np.isfinite(mags[i])
        scale = ok & odd
        if not scale.any():
            continue
        median = max(float(np.median(mags[i, scale])), 1e-20)
        out[i, ok] = (
            3
            * four[i, ok].real
            / np.maximum(mags[i, ok], 1e-20)
            * np.minimum(2, mags[i, ok] / median)
        )
    return out


def descrambler(bits):
    return 1 - 2 * field_soft.PN[(21465 + (bits ^ 7)) % len(field_soft.PN)].astype(np.int8)


@cache
def geometry(length):
    directory = template(length)
    tags = np.flatnonzero(directory >= 0)
    record = 8 * length
    positions = np.r_[record + layout_evidence.MARKERS, tags]
    signs = (
        2 * np.r_[layout_evidence.KNOWN[layout_evidence.MARKERS], directory[tags]].astype(int) - 1
    )
    sites = positions + field_soft.BASE
    keep = sites % 2 == PRIMARY_PARITY
    fixed = sites[keep], (signs * descrambler(positions))[keep]
    exp = record + np.stack([field_soft.RECORD_OFFSETS[a][52:63] for a in "xyz"])
    esites = field_soft.BASE + exp
    return fixed, esites, np.where(esites % 2 == PRIMARY_PARITY, descrambler(exp), 0)


def scores(projected):
    """Return signed log evidence versus uniform bits for 7 placements and 8 lengths."""
    z = np.asarray(projected)
    if z.ndim != 3 or z.shape[1:] != (4, len(layout_evidence.DATA)):
        raise ValueError("expected a stack of projected resources")
    result = np.zeros((len(z), len(layout_evidence.ARMS), len(LENGTHS)))
    for arm, (source, shift) in enumerate(
        zip(layout_signature.SOURCES, layout_signature.SHIFTS, strict=True)
    ):
        grid = z[:, source].astype(float) * (-1 if arm == 4 else 1)
        for k, length in enumerate(LENGTHS):
            (sites, factor), esites, efactor = geometry(int(length))
            v = grid[:, sites + shift] * factor
            score = (np.log(2) - np.logaddexp(0, -v)).sum(axis=1)
            val = grid[:, esites + shift] * efactor / 2
            # log P(sign|v)/P(sign|0) = v*sign/2 - log(cosh(v/2)).
            # Integrate the eleven exponent bits jointly for each axis.
            for axis in range(3):
                half = val[:, axis]
                if np.any(half):
                    score += logsumexp(half @ EXP_SIGNS.T + np.log(MASS), axis=1)
                    score -= (np.logaddexp(half, -half) - np.log(2)).sum(axis=1)
            result[:, arm, k] = score
    return result


def decide(values, minimum, separation):
    """A rival includes the null with score zero. Multiple placements veto a target."""
    order = np.argsort(values, axis=-1)
    top = np.take_along_axis(values, order[:, :, -2:], axis=-1)
    score = top[:, :, -1]
    margin = score - np.maximum(0, top[:, :, 0])
    choices = np.where((score >= minimum) & (margin >= separation), LENGTHS[order[:, :, -1]], 0)
    return choices, score, margin


def assess(projected, slots):
    """Assess every individual slot and retain the directly observed signs on admitted layouts."""
    slots = np.asarray(slots)
    if len(slots) != len(projected) or slots.ndim != 1 or np.any(np.diff(slots) <= 0):
        raise ValueError("expected sorted unique slot numbers for all projected frames")
    values = scores(projected)
    choices, top, margin = decide(values, MIN_SCORE, MIN_MARGIN)
    strongest = LENGTHS[values.argmax(axis=-1)]
    veto = (choices[:, 0] != 0) & (choices[:, 1:] != 0).any(axis=1)
    passed = np.where(veto, 0, choices[:, 0])
    alts = (passed != 0) & (passed != 24)
    supported = np.isin(passed, tuple(WITNESSES))
    doc = dict(
        tested=len(slots),
        fixed_24=int((passed == 24).sum()),
        alternates=int(alts.sum()),
        field_comparisons=int(supported.sum()),
        structural_only=int((alts & ~supported).sum()),
        vetoed=int(veto.sum()),
        abstained=int((choices[:, 0] == 0).sum()),
        lengths={
            str(length): int((passed == length).sum())
            for length in LENGTHS
            if np.any(passed == length)
        },
        controls={
            name: int(n)
            for name, n in zip(
                layout_evidence.ARMS[1:], (choices[:, 1:] != 0).sum(axis=0), strict=True
            )
        },
    )
    frames = []
    for i, slot in enumerate(slots):
        length = int(passed[i])
        if veto[i]:
            status = "control_veto"
        elif not length:
            status = "no_candidate"
        elif length == 24:
            status = "candidate_fixed24"
        elif supported[i]:
            status = "candidate_alternate"
        else:
            status = "structural_only"
        row = dict(
            slot=int(slot),
            status=status,
            directory_bytes=length or None,
            placements={
                name: dict(
                    best_length=int(strongest[i, a]),
                    nomination=int(choices[i, a]) or None,
                    score=float(top[i, a]),
                    margin=float(margin[i, a]),
                )
                for a, name in enumerate(layout_evidence.ARMS)
            },
        )
        if length == 24 or supported[i]:
            physical = np.sign(projected[i, 0]).astype(np.int8)
            row["fixed_24"] = layout_signature.read_fields(physical, 24, PRIMARY_PARITY)
            if supported[i]:
                row["proposed"] = layout_signature.read_fields(physical, length, PRIMARY_PARITY)
                row["externally_checked_fields"] = list(WITNESSES[length])
        frames.append(row)
    return doc, frames
