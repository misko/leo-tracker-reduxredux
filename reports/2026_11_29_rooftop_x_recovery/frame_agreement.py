"""Matched held-quarter comparisons of measured ID and X signs on a common frame grid."""

import json
from pathlib import Path

import numpy as np

REPORTS = Path(__file__).resolve().parents[1]
GROUPS = {
    "id16": slice(0, 16),
    "x63_48": slice(16, 32),
    "x63_37": slice(16, 43),
    "x36_0": slice(43, 80),
}


def external_004(manifest_sha256):
    """Accepted RF ID and modeled X signs stable throughout the causal time bracket."""
    orbit = json.loads((REPORTS / "2026_11_29_rooftop_x_bits/orbit_x_rooftop.json").read_bytes())
    (decision,) = json.loads(
        (REPORTS / "2026_11_29_rooftop_manual_id/causal-id.json").read_bytes()
    )["decisions"]
    if (
        orbit["source"]["manifest_sha256"] != manifest_sha256
        or orbit["clock_sha256"] != decision["rf_sha256"]
        or orbit["catalog_sha256"] != decision["catalog_sha256"]
        or orbit["host_utc_bracket_ns"] != decision["host_utc_bracket_ns"]
        or orbit["catalog_collected_ns"] >= orbit["host_utc_bracket_ns"][0]
        or decision["low16"] != 31334
    ):
        raise ValueError("external ID and orbit require the verified historical 004 recording")
    stable = orbit["tests"]["all_bracket_stable"]
    bits = sorted(stable["bits_lsb0"], reverse=True)
    reference = np.full(80, np.nan)
    reference[:16] = 1 - 2 * ((decision["low16"] >> np.arange(15, -1, -1)) & 1)
    for bit, value in zip(bits, stable["expected_prefix_msb_first"], strict=True):
        reference[79 - bit] = 1 - 2 * int(value)
    return reference


def static_signs(measured, accepted, eligible, quarters):
    """Train a sign for each bit on clean frames outside the held physical 50 ms quarter."""
    reference = np.full_like(measured, np.nan)
    for q in range(4):
        training = measured[eligible & (quarters != q)]
        votes = np.nansum(training, axis=0)
        sign = np.where(votes == 0, np.nan, np.sign(votes))
        reference[accepted & (quarters == q)] = sign
    return reference


def motion_signs(slots, times, eligible, quarters, prediction):
    """Map held predictions to absolute slot IDs; each estimator's fit excluded that quarter."""
    axes = []
    for key, value in (("estimator", "17_carrier"), ("model", "moving"), ("arm", "target")):
        indices = np.flatnonzero(np.asarray(prediction[key]) == value)
        if len(indices) != 1:
            raise ValueError(f"expected exactly one {key}={value}")
        axes.append(indices[0])
    fit_slots = np.asarray(prediction["slots"])
    lookup = {s: i for i, s in enumerate(slots)}
    if len(np.unique(fit_slots)) != len(fit_slots) or not all(s in lookup for s in fit_slots):
        raise ValueError("duplicate or unknown held-prediction slot")
    rows = np.asarray([lookup[s] for s in fit_slots], dtype=int)
    if (
        not eligible[rows].all()
        or not np.array_equal(quarters[rows], prediction["quarter"])
        or not np.allclose(times[rows], prediction["t"], rtol=0, atol=1e-10)
    ):
        raise ValueError("prediction slot, time, eligibility or held quarter differs")
    bits = np.asarray(prediction["bits_lsb0"])
    if not np.array_equal(np.sort(bits), np.arange(64)):
        raise ValueError("prediction must contain every X bit index")
    expected = np.asarray(prediction["predicted_sign"])[:, axes[0], axes[1], axes[2]]
    if expected.shape != (len(rows), 64) or not np.isin(expected, (-1, 1)).all():
        raise ValueError("invalid moving X sign table")
    result = np.full((len(slots), 64), np.nan)
    result[rows] = expected[:, np.argsort(bits)[::-1]]
    return result


def metrics(values, site_mask):
    valid = np.isfinite(values) & site_mask
    data = values[valid]
    positive = int((data > 0).sum())
    nonzero = int(np.count_nonzero(data))
    return dict(
        frames=int(valid.any(axis=1).sum()),
        cells=len(data),
        zero_strength=len(data) - nonzero,
        agreeing=positive,
        sign_agreement=positive / nonzero if nonzero else None,
        mean_signed=float(data.mean()) if len(data) else None,
    )


def compare(fields, prediction, *, external=None):
    """Return full-slot sign references and signed agreement, plus clean matched-row summaries.

    Columns are ID15..0 followed by X63..0. NaN denotes missing support or no prediction.
    The static comparison uses the same three-quarter soft-sign vote for ID and X.
    The held comparison uses that ID vote and the separately trained moving model for X.
    """
    slots = np.asarray(fields["slots"])
    times = np.asarray(fields["t"])
    accepted, eligible, clipped = (
        np.asarray(fields[key]) for key in ("accepted", "eligible", "clipped")
    )
    data = np.asarray(fields["signed"], dtype=float)
    if (
        slots.ndim != 1
        or len(np.unique(slots)) != len(slots)
        or data.shape != (len(slots), 80)
        or times.shape != slots.shape
        or any(a.shape != slots.shape or a.dtype != bool for a in (accepted, eligible, clipped))
        or np.any(eligible & (~accepted | clipped))
        or not np.all((times[accepted] >= 0) & (times[accepted] < 0.2))
        or np.any(np.isinf(data))
        or np.any(np.abs(data[np.isfinite(data)]) > 1 + 1e-10)
    ):
        raise ValueError("expected aligned burst slots, clean eligibility and finite signed scores")
    quarters = np.full(len(slots), -1)
    quarters[accepted] = (times[accepted] / 0.05).astype(int)
    static = static_signs(data, accepted, eligible, quarters)
    held = static.copy()
    moving = motion_signs(slots, times, eligible, quarters, prediction)
    held[:, 16:] = moving
    ext = np.full_like(data, np.nan)
    if external is not None:
        external = np.asarray(external)
        if external.shape != (80,) or not (np.isnan(external) | np.isin(external, (-1, 1))).all():
            raise ValueError("external reference must contain 80 signs or NaNs")
        ext[accepted] = external
    common = eligible & np.isfinite(moving).all(axis=1)
    arrays = {"common_frames": common}
    summary = {
        "common_frames": int(common.sum()),
        "interpretation": {
            "static": "Each bit's sign was estimated from eligible frames in other quarters.",
            "held": "ID uses the same held-quarter vote. X uses the other-quarter moving fit.",
            "external": "Historical 004 only. ID comes from the accepted same-burst RF result. "
            "Only X signs stable throughout the causal orbital time bracket are defined.",
            "x63_37": "These X bits participated in training the moving model.",
            "x36_0": "Exploratory model extrapolations outside the fitted bit range.",
        },
    }
    for name, reference in (("static", static), ("held", held), ("external", ext)):
        score = data * reference
        arrays[name + "_expected"] = reference
        arrays[name + "_agreement"] = score
        # ID and X63..48 have equal widths. Mask the same aligned pairs in both groups so
        # a missing ID or X measurement cannot silently change either denominator.
        paired = common[:, None] & np.isfinite(score[:, :16]) & np.isfinite(score[:, 16:32])
        summary[name] = {
            group: metrics(
                score[:, selection], paired if group in ("id16", "x63_48") else common[:, None]
            )
            for group, selection in GROUPS.items()
        }
    return arrays, summary
