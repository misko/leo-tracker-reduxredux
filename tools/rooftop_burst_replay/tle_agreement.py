"""Match a ground track to pre-arm historical TLE-to-newer-TLE comparisons."""

import hashlib
import json
from functools import lru_cache
from pathlib import Path

import numpy as np

HOUR_NS = 3_600_000_000_000
MIN_PEERS = 100
SCHEMA = "leo.tle-peer-ground-agreement/v1"
LIMITS = dict(inclination_deg=2.0, altitude_m=30_000.0, absolute_latitude_deg=12.0)
DATA = "tle-agreement-v1.npz"
META = "tle-agreement-v1.json"
FIELDS = ("norad", "time_s", "lead_h", "inc_deg", "alt_m", "abs_lat_deg", "distance_m")


def _missing(reason, **details):
    return dict(status="unavailable", reason=reason, **details)


@lru_cache(maxsize=1)
def _load():
    root = Path(__file__).parent
    metadata = json.loads((root / META).read_text())
    path = root / DATA
    if (
        metadata["schema"] != SCHEMA
        or hashlib.sha256(path.read_bytes()).hexdigest() != metadata["data_sha256"]
    ):
        raise ValueError("calibration provenance mismatch")
    with np.load(path, allow_pickle=False) as stored:
        rows = {name: stored[name] for name in FIELDS}
    n = metadata["comparisons"]
    if n <= 0 or not all(v.shape == (n,) and np.isfinite(v).all() for v in rows.values()):
        raise ValueError("calibration rows invalid")
    if (
        np.max(rows["time_s"]) * 1_000_000_000 >= metadata["cutoff_utc_ns"]
        or any(s["collected_utc_ns"] >= metadata["cutoff_utc_ns"] for s in metadata["catalogs"])
        or np.min(rows["distance_m"]) < 0
    ):
        raise ValueError("calibration exceeds declared population bounds")
    return metadata, rows


def assess(
    *,
    norad,
    element_epoch_ns,
    midpoint_ns,
    before_arm_ns,
    inclination_deg,
    altitude_m,
    latitude_deg,
):
    """One nearest matched historical comparison per distinct, target-excluded spacecraft."""
    try:
        meta, rows = _load()
    except (OSError, ValueError, KeyError, TypeError) as error:
        return _missing(
            f"Historical TLE agreement table unavailable ({error})", reason_code="table_unavailable"
        )
    cutoff = int(meta["cutoff_utc_ns"])
    lead = (midpoint_ns - element_epoch_ns) / HOUR_NS
    if before_arm_ns <= cutoff or not element_epoch_ns < before_arm_ns <= midpoint_ns:
        return _missing("Calibration or selected element was not available before arming")
    if not 0 < lead <= 72 or not np.isfinite([inclination_deg, altitude_m, latitude_deg]).all():
        return _missing("Selected element lead or orbital geometry is outside calibration support")
    tol_h = max(3.0, 0.20 * lead)
    dimensions = (
        ("lead_h", lead, tol_h),
        ("inc_deg", inclination_deg, LIMITS["inclination_deg"]),
        ("alt_m", altitude_m, LIMITS["altitude_m"]),
        ("abs_lat_deg", abs(latitude_deg), LIMITS["absolute_latitude_deg"]),
    )
    keep = rows["norad"] != norad
    score = np.zeros(len(keep))
    for name, center, scale in dimensions:
        delta = (rows[name] - center) / scale
        keep &= abs(delta) <= 1.0
        score += delta * delta
    indices = np.flatnonzero(keep)
    ordered = indices[np.lexsort((indices, score[indices], rows["norad"][indices]))]
    _, first = np.unique(rows["norad"][ordered], return_index=True)
    chosen = ordered[first]
    details = dict(peer_n=len(chosen), lead_hours=float(lead), cutoff_utc_ns=cutoff)
    if len(chosen) < MIN_PEERS:
        return _missing(
            f"Fewer than {MIN_PEERS} matched distinct historical peer spacecraft", **details
        )
    values = rows["distance_m"][chosen]
    epochs = rows["time_s"][chosen]
    return dict(
        status="available",
        radius_m=float(np.quantile(values, 0.95, method="higher")),
        p50_m=float(np.median(values)),
        comparison_start_utc_ns=int(epochs.min()) * 1_000_000_000,
        comparison_end_utc_ns=int(epochs.max()) * 1_000_000_000,
        peer_lead_hours=[float(rows["lead_h"][chosen].min()), float(rows["lead_h"][chosen].max())],
        match_tolerances={**LIMITS, "lead_hours": tol_h},
        calibration_sha256=meta["data_sha256"],
        reference=(
            "Historical 95th percentile of older-versus-newer TLE subpoint separation, "
            "conditional on the selected identity. Absolute orbit error is unmeasured."
        ),
        **details,
    )
