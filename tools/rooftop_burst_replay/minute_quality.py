"""Receiver level and control-referenced preamble quality for sealed rooftop windows."""

from math import fsum, isfinite, log10

import numpy as np

from leo.analysis.starlink.interior_waveform import RATE, SLOT, SPACING

USEFUL = RATE // SPACING
PREFIX = SLOT - USEFUL
SYMBOLS_PER_BLOCK = 72


def _db(power):
    return 10.0 * log10(power) if power > 0 else None


def _fraction(placement):
    """Return the mean projected-energy fraction of the PSS and SSS."""
    primary, secondary = placement["sync"]
    if not all(isfinite(v) and 0 <= v <= 1 + 1e-6 for v in (primary, secondary)):
        raise ValueError("expected two normalized preamble correlations")
    return (min(primary, 1.0) ** 2 + min(secondary, 1.0) ** 2) / 2


def _preamble_metrics(target_sum, control_sum, count):
    target = target_sum / count if count else None
    control = control_sum / count if count else None
    contrast = _db(target / control) if control else None
    proxy = None
    if count and control < target < 1.0:
        # If T = (S + C*N)/(S + N), then (T-C)/(1-T) estimates S/N.
        # Residual N includes interference, imperfect timing, channel and template mismatch.
        proxy = _db((target - control) / (1.0 - target))
    return dict(
        paired_slots=count,
        target_projection_fraction=target,
        control_projection_fraction=control,
        preamble_control_contrast_db=contrast,
        preamble_sinr_proxy_db=proxy,
    )


def slot_quality(slot):
    target, controls = slot.get("target"), slot["controls"]
    if not target or not {"time_342us", "time_620us"}.issubset(controls):
        return _preamble_metrics(0, 0, 0)
    background = (_fraction(controls["time_342us"]) + _fraction(controls["time_620us"])) / 2
    return _preamble_metrics(_fraction(target), background, 1)


def quality(receipt, measured):
    """Combine exact ADC statistics and folded, control-paired preamble projections.

    Receiver power uses the verifier's mean I/Q component power relative to ADC full scale.
    Each timing opportunity contributes equal weight even when it fails the frame gate.
    Both time-displaced controls use the target's templates and timing-search budget.
    The wrong-lag arm shares the target PSS and cannot supply an independent background.
    """
    stats = receipt["per_frame_statistics"]
    bits = receipt["adc_bits"]
    full_scale = 1 << (bits - 1)
    samples = sum(s["complex_samples"] for s in stats)
    if (
        not stats
        or samples != receipt["samples_per_rx"]
        or any(
            s["complex_samples"] <= 0
            or s["components"] != 2 * s["complex_samples"]
            or s["adc_bits"] != bits
            for s in stats
        )
    ):
        raise ValueError("inconsistent science refill geometry")
    components = 2 * samples
    energy = sum(s["energy_sum"] for s in stats)
    clipped = sum(s["clipped_complex_samples"] for s in stats)
    peak = max(s["peak_abs_component"] for s in stats)
    tracks, totals = [], []
    for number, track in enumerate(measured["tracks"], start=1):
        targets, controls = [], []
        for slot in track["slots"]:
            target = slot.get("target")
            displaced = slot["controls"]
            if not target or "time_342us" not in displaced or "time_620us" not in displaced:
                continue
            targets.append(_fraction(target))
            controls.append(
                (_fraction(displaced["time_342us"]) + _fraction(displaced["time_620us"])) / 2
            )
        values = fsum(targets), fsum(controls), len(targets)
        totals.append(values)
        tracks.append(dict(clock=number, **_preamble_metrics(*values)))
    return dict(
        samples=samples,
        adc_bits=bits,
        power_dbfs=_db(energy / (components * full_scale**2)),
        peak_dbfs=_db((peak / full_scale) ** 2),
        clipped_samples=clipped,
        clipping_ppm=1e6 * clipped / samples,
        refill_power_dbfs=[_db(s["energy_sum"] / (s["components"] * full_scale**2)) for s in stats],
        tracks=tracks,
        **_preamble_metrics(
            fsum(t for t, _, _ in totals),
            fsum(c for _, c, _ in totals),
            sum(n for _, _, n in totals),
        ),
    )


def _prefix_profile(profile):
    centered = profile - profile.mean(axis=1, keepdims=True)
    return sum(np.roll(centered, shift, axis=1) for shift in range(PREFIX)) / PREFIX


def _folded_prefix_score(iq, lag, period, *, displaced=False):
    """Even/odd cross-power of periodic lag covariance; no fitted phase or CFO."""
    length = ((len(iq) - lag) // (SYMBOLS_PER_BLOCK * period)) * SYMBOLS_PER_BLOCK * period
    if length <= 0:
        return None, None
    left, right = iq[:length], iq[lag : lag + length]
    shape = (-1, SYMBOLS_PER_BLOCK, period)

    def power(chunk):
        return (chunk.real**2 + chunk.imag**2).reshape(shape).mean(axis=(1, 2))

    scale = power(left) * power(right)
    good = scale > 0
    if not good.any():
        return None, None
    products = (left * right.conj()).reshape(shape)
    even = _prefix_profile(products[:, ::2].mean(axis=1))
    odd = _prefix_profile(products[:, 1::2].mean(axis=1))

    def cross(second):
        real = (even.real * second.real + even.imag * second.imag).mean(axis=1)
        return 1e6 * float(np.mean(real[good] / scale[good]))

    return cross(odd), cross(np.roll(odd, period // 3, axis=1)) if displaced else None


def cp_quality(samples, *, sample_rate_hz=RATE):
    """Blind OFDM cyclic-prefix contrast in four disjoint equal-length time quarters.

    Report a quarter only when the target and all five matched control measurements
    exist. Scores are covariance cross-power normalized by receiver power squared,
    expressed in parts per million. Passing several quarters is descriptive evidence
    of the selected lag/period structure. The score has no calibrated false-alarm rate.
    """
    if sample_rate_hz != RATE:
        raise ValueError("cyclic-prefix audit requires native 60 MS/s IQ")
    samples = np.asarray(samples)
    if not (
        (samples.ndim == 1 and np.iscomplexobj(samples))
        or (samples.ndim == 2 and samples.shape[1] == 2 and samples.dtype.kind == "i")
    ):
        raise ValueError("expected complex IQ or two signed integer I/Q components")
    quarters, margins = [], []
    for segment in np.array_split(samples, 4):
        if segment.ndim == 2:
            iq = segment[:, 0].astype("float32") + 1j * segment[:, 1].astype("float32")
        else:
            iq = segment.astype("complex64", copy=False)
        target, translated = _folded_prefix_score(iq, USEFUL, SLOT, displaced=True)
        controls = {"phase_shift_88": translated}
        for name, lag, period in (
            ("lag_240", USEFUL - 16, SLOT),
            ("lag_272", USEFUL + 16, SLOT),
            ("period_261", USEFUL, SLOT - 3),
            ("period_267", USEFUL, SLOT + 3),
        ):
            controls[name], _ = _folded_prefix_score(iq, lag, period)
        complete = all(v is not None for v in controls.values())
        reference = max(controls.values()) if complete else None
        margin = target - reference if reference is not None and target is not None else None
        quarters.append(
            dict(
                target_ppm=target,
                strongest_control_ppm=reference,
                controls_ppm=controls,
                samples=len(segment),
            )
        )
        margins.append(margin)
    return dict(
        tested_quarters=sum(m is not None for m in margins),
        positive_quarters=sum(m is not None and m > 0 for m in margins),
        quarter_margins_ppm=margins,
        quarters=quarters,
    )
