"""Read report-bound maps from the sealed analysis or an atomic historical supplement."""

import hashlib
import json
import re

from leo.contracts import rooftop_ground_tracks as contract
from leo.storage import minute_profiles

MANIFEST = contract.MANIFEST
DIRECTORY = ".ground-tracks-v1"


def supplemental_assets(burst, clocks, seal, bundle):
    """Only this report's known clock files can be exposed through the supplemental manifest."""
    contract.verify_binding(burst, seal, bundle)
    files = bundle["artifacts"]
    allowed = {MANIFEST} | {
        "full/" + f for c in clocks for f in contract.filenames(c["clock"]).values()
    }
    if not isinstance(files, dict) or MANIFEST not in files or not set(files) <= allowed:
        raise ValueError("Unexpected file in ground-track supplement")
    assets = minute_profiles.artifacts(files, minute_profiles.SECOND_FS05_SCHEMA)
    for entry in assets.values():
        entry["supplement"] = DIRECTORY
    return assets


def projection(burst, clocks, assets, read):
    """Hash every JSON record before passing small per-clock summaries to the scan detail."""

    def verified(name):
        alias = "full--" + name
        raw = read(assets[alias])
        if hashlib.sha256(raw).hexdigest() != assets[alias]["sha256"]:
            raise ValueError("Ground-track data differ from the published hash")
        return json.loads(raw)

    manifest = verified("ground-tracks.json")
    needed = contract.required_files(burst, clocks, manifest)
    available = {a["path"] for a in assets.values() if contract.is_map_file(a["path"])}
    if available != needed:
        raise ValueError("Ground-track file set differs from its manifest")
    rows = []
    for c in manifest["clocks"]:
        clock, status = c["clock"], c["status"]
        doc = verified(c["json"])
        if (doc["schema"], doc["recording"], doc["clock"], doc["status"]) != (
            "leo.rooftop-ground-track-clock/v1",
            burst,
            clock,
            status,
        ):
            raise ValueError("Ground-track trajectory belongs to a different clock")
        row = dict(clock=clock, status=status, data="full--" + c["json"])
        rf_axes = doc.get("rf_axes", {})
        if rf_axes.get("status") == "available":
            row["rf_axes"] = {k: rf_axes[k] for k in ("axes", "elapsed_s", "frame", "source")}
        if status == "unavailable":
            row["reason"] = c.get("reason") or doc["reason"]
        else:
            for key in ("global_png", "local_png"):
                row[key] = "full--" + c[key]
            tle = doc["tle"]
            if not re.fullmatch(r"[a-f0-9]{64}", tle["catalog_sha256"]):
                raise ValueError("Missing catalog snapshot digest")
            bracket = doc["midpoint_bounds_utc_ns"]
            if len(bracket) != 2 or not bracket[0] <= doc["midpoint_utc_ns"] <= bracket[1]:
                raise ValueError("Inconsistent capture time bounds")
            row.update(
                name=doc["name"],
                norad=doc["norad"],
                tle={
                    k: tle[k]
                    for k in (
                        "line1",
                        "line2",
                        "provider",
                        "element_epoch_utc_ns",
                        "collected_utc_ns",
                        "catalog_sha256",
                    )
                },
                midpoint_bounds_ms=(bracket[1] - bracket[0]) / 1e6,
                rf_status=doc["rf"]["status"],
            )
            span = doc["rf"].get("observed_span_s")
            if row["rf_status"] == "conditional_xy" and span is not None:
                if len(span) != 2 or not 0 <= span[0] <= span[1] <= 1:
                    raise ValueError("RF observation span lies outside the science interval")
                row["rf_observed_span_s"] = span
            science = doc["science"]
            elevation = doc.get("elevation", {})
            verified_height = elevation.get("status") == "available"
            surface = elevation if verified_height else elevation.get("reference_surface", {})
            if surface.get("status") == "available":
                if len(surface["tle_deg"]) != len(science["utc_ns"]) or (
                    "rf_conditional_deg" in surface
                    and len(surface["rf_conditional_deg"]) != len(science["utc_ns"])
                ):
                    raise ValueError("Elevation samples differ from science epochs")
                epochs = [0, len(science["utc_ns"]) // 2, -1]
                row["elevation"] = dict(
                    verified_height=verified_height,
                    height_m=surface["height_m"],
                    station_revision=surface["station_revision"],
                    tle_deg=[surface["tle_deg"][i] for i in epochs],
                )
                if "rf_conditional_deg" in surface:
                    row["elevation"]["rf_conditional_deg"] = [
                        surface["rf_conditional_deg"][i] for i in epochs
                    ]
            elif elevation.get("reason"):
                row["elevation_reason"] = elevation["reason"]
            agreement = doc.get("tle_agreement", {})
            if agreement.get("status") == "available":
                row["tle_agreement"] = {
                    key: agreement[key] for key in ("radius_m", "peer_n", "p50_m")
                }
            row["positions"] = [
                {
                    field: science[field][i]
                    for field in ("utc_ns", "latitude_deg", "longitude_deg", "altitude_m")
                }
                for i in (0, len(science["utc_ns"]) // 2, -1)
            ]
        rows.append(row)
    return dict(status=manifest["status"], clocks=rows)
