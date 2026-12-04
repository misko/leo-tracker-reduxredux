"""Measure binary phase structure on symbol 3 of the presumed first Code 5 allocation."""

import numpy as np

from tools.rooftop_burst_replay.channel_reference import DATA
from tools.rooftop_burst_replay.layout_evidence import FOLLOWING_CORRECTION

# Symbol 2 starts with 228 other resources. Symbol 3 continues the 2,048-bit
# first word; only its second 1,024 positions carry parity.
_WORD_BIT = len(DATA) + np.arange(len(DATA)) - 228
PARITY = (_WORD_BIT >= 1024) & (_WORD_BIT < 2048)
_QUALIFIED_TONES = (203, 204)
_LOG_I0 = np.log(np.i0(2.0))


def phase_likelihood(values):
    """Return angular log-likelihood per tone versus QPSK and uniform phase.

    Input is a finite vector of nonzero, symbol-specific PN-corrected
    complex products in frequency order. Fit a BPSK axis on alternate tones
    and score the other half, then reverse. Both competing modulations use
    the same axis and a fixed angular concentration of two.
    """
    amplitude = np.abs(values)
    phasor = values / np.maximum(amplitude, 1e-20)
    weight = np.minimum(2.0, amplitude / np.maximum(np.median(amplitude), 1e-20))
    banks = np.arange(len(values)) % 2
    versus_qpsk = []
    versus_uniform = []
    for bank in (0, 1):
        fit = banks != bank
        test = ~fit
        axis = 0.5 * np.angle(np.sum(weight[fit] * phasor[fit] ** 2))
        held = phasor[test] * np.exp(-1j * axis)
        in_phase = np.cosh(2 * held.real)
        quadrature = np.cosh(2 * held.imag)
        versus_qpsk.append(
            np.average(np.log(2 * in_phase / (in_phase + quadrature)), weights=weight[test])
        )
        versus_uniform.append(np.average(np.log(in_phase) - _LOG_I0, weights=weight[test]))
    return float(np.mean(versus_qpsk)), float(np.mean(versus_uniform))


def _arm(pair, mask):
    out = dict(
        status="unavailable",
        tones=0,
        score=None,
        bpsk_vs_qpsk=None,
        bpsk_vs_uniform=None,
        candidate=None,
        wrong_pn_score=None,
        wrong_pn_candidate=None,
    )
    if pair is None:
        return out
    pair = np.asarray(pair)
    if pair.shape != (2, len(DATA)):
        raise ValueError(
            "expected the unmodified target/following pair returned by channel.products"
        )
    raw = pair[1, mask]
    amplitude = np.abs(raw)
    usable = np.isfinite(amplitude) & (amplitude > 0)
    out["tones"] = int(usable.sum())
    if len(raw) not in _QUALIFIED_TONES:
        out["status"] = (
            "insufficient_coverage" if len(raw) < min(_QUALIFIED_TONES) else "unqualified_coverage"
        )
        return out
    if not usable.all():
        out["status"] = "invalid_tones"
        return out
    qpsk, uniform = phase_likelihood(raw * FOLLOWING_CORRECTION[mask])
    score = min(qpsk, uniform)
    wrong = min(phase_likelihood(raw))
    out.update(
        status="measured",
        score=score,
        bpsk_vs_qpsk=qpsk,
        bpsk_vs_uniform=uniform,
        candidate=score > 0.0,
        wrong_pn_score=wrong,
        wrong_pn_candidate=wrong > 0.0,
    )
    return out


def assess(target_pair, displaced_342_pair, displaced_620_pair, available):
    """Score symbol 3 on the primary and two actual time-displaced apertures.

    Each pair is the unmodified output of channel.products, or None for a
    missing placement. The boolean mask is the observed DATA grid at the
    frame's CFO. Controls are diagnostics. The result reports compatibility
    with BPSK, independently of any directory, ID, field sign or orbit.
    """
    available = np.asarray(available)
    if available.shape != (len(DATA),) or available.dtype != bool:
        raise ValueError("expected a boolean DATA coverage mask at the frame CFO")
    mask = available & PARITY
    arms = {
        name: _arm(pair, mask)
        for name, pair in (
            ("target", target_pair),
            ("displaced_342us", displaced_342_pair),
            ("displaced_620us", displaced_620_pair),
        )
    }
    target = arms["target"]
    return dict(status=target["status"], candidate=target["candidate"], arms=arms)
