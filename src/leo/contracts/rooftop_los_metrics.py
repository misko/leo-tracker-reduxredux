"""Files and tabular fields shared by the FULLSAMP05 line-of-sight publisher and readers."""

import re

from leo.contracts.digests import canonical_digest

DIRECTORY = ".los-metrics-v1"
MANIFEST = "full/los-metrics.json"
CSV = "full/los-metrics.csv"
ASSETS = (
    MANIFEST,
    CSV,
    *(
        f"full/los-{plot}.png"
        for plot in ("carrier", "acceleration", "velocity-change", "disagreement")
    ),
)
SENSORS = ("preamble", "cyclic_prefix", "frame_stretch")
CSV_FIELDS = (
    "recording",
    "algorithm_name",
    "scan_status",
    "midpoint_utc_ns",
    "time_uncertainty_s",
    "serial",
    "channel",
    "tuning",
    "sample_rate_hz",
    "sky_frequency_hz",
    "source_capture_sha256",
    "history_status",
    "clock",
    "association",
    "norad",
    "name",
    *(
        f"{sensor}_{name}"
        for sensor in SENSORS
        for name in ("status", "reason", "samples", "held_samples", "apparent_mps")
    ),
    "preamble_cfo_hz",
    "cyclic_prefix_cfo_hz",
    "carrier_common_frames",
    "carrier_median_delta_hz",
    "carrier_p90_abs_delta_hz",
    *(
        f"{section}_{name}"
        for section, unit in (("acceleration", "mps2"), ("change", "mps"), ("absolute", "mps"))
        for name in (
            "status",
            "reason",
            "method",
            "sensors",
            *(
                f"{k}_{unit}"
                for k in (*SENSORS, "consensus", "spread", "tle", "consensus_minus_tle")
            ),
            *(f"{sensor}_minus_tle_{unit}" for sensor in SENSORS),
        )
    ),
    "previous_recording",
    "previous_clock",
    "interval_s",
    "donor_recording",
    "donor_age_s",
)


def validate_bundle(bundle, burst, seal):
    if (
        not isinstance(bundle, dict)
        or bundle.get("schema") != "leo.rooftop-los-supplement/v1"
        or bundle.get("recording") != burst
        or bundle.get("summary_sha256") != seal["summary.json"]
        or bundle.get("parent_seal_sha256") != canonical_digest(seal).removeprefix("sha256:")
    ):
        raise ValueError("LOS supplement differs from its parent report")
    assets = bundle.get("assets")
    if (
        not isinstance(assets, dict)
        or set(assets) != set(ASSETS)
        or any(
            not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v) for v in assets.values()
        )
    ):
        raise ValueError("Unexpected LOS supplement file set or digest")
