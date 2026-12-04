"""Read the optional sealed summary of alternate-address tests on one FULLSAMP05 scan."""

import hashlib
import json

from leo.storage.minute_offsets import DIRECTORIES, NOMINAL

FILENAME = "xyz-decision-audit.json"
SCHEMA = "leo.rooftop-xyz-decision-audit/v1"
PLACEMENTS = ("target", "following", "displaced_342us", "displaced_620us")


def count(row, key):
    value = row[key]
    if type(value) is not int or value < 0:
        raise ValueError(f"Invalid decision count for {key}")
    return value


def project(document, recording, clocks):
    if (
        document["schema"] != SCHEMA
        or document["recording"] != recording
        or document["algorithm_name"] != "FULLSAMP05"
        or document["nominal_directory_bytes"] != NOMINAL
    ):
        raise ValueError("Decision audit belongs to a different schema or recording")
    source = document["summary"]
    stages = {
        key: count(source, key)
        for key in (
            "clocks",
            "opportunities",
            "accepted_frames",
            "eligible_frames",
            "supported_frames",
            "fill_frames",
        )
    }
    if (
        stages["clocks"] != len(clocks)
        or stages["accepted_frames"] != sum(c["accepted_frames"] for c in clocks)
        or not (
            stages["fill_frames"]
            <= stages["supported_frames"]
            <= stages["eligible_frames"]
            <= stages["accepted_frames"]
            <= stages["opportunities"]
        )
    ):
        raise ValueError("Inconsistent decision funnel for acquired clocks")
    status = (
        "no_clock"
        if not clocks
        else "evaluated"
        if stages["supported_frames"]
        else "no_supported_alternate"
    )
    if source["status"] != status:
        raise ValueError("Decision status differs from the examined frames")
    if "scored_frames" in source:
        stages["scored_frames"] = count(source, "scored_frames")
        if not stages["supported_frames"] <= stages["scored_frames"] <= stages["eligible_frames"]:
            raise ValueError("Scored frame count differs from the marker funnel")

    directories = {}
    for layout in source["directories"]:
        size = count(layout, "directory_bytes")
        if size not in DIRECTORIES or size == NOMINAL or size in directories:
            raise ValueError("Unknown or duplicate alternate directory")
        directories[size] = count(layout, "frames")
    supported = stages["supported_frames"]
    if not (
        max(directories.values(), default=0)
        <= supported
        <= sum(directories.values())
        <= 2 * supported
    ):
        raise ValueError("Directory counts differ from the alternate frame count")

    axes = {}
    for axis in "XYZ":
        measured = source["axes"][axis]
        row = {
            key: count(measured, key)
            for key in ("baseline", "added", "shadow_added", "conflicts", "shadow_conflicts")
        }
        for key in ("new_clock_sites", "added_repeated_folds_sites"):
            if key in measured:
                row[key] = count(measured, key)
                if row[key] > row["added"] or row[key] > 64 * len(clocks):
                    raise ValueError("Clock-bit count exceeds its evidence")
        if (
            row["added"] > stages["fill_frames"] * 64
            or row["shadow_added"] < row["added"]
            or row["baseline"] + row["shadow_added"] > stages["accepted_frames"] * 64
            or row["baseline"] != sum(c["upper_sign_estimates"][axis]["promoted"] for c in clocks)
        ):
            raise ValueError("Frame-bit count exceeds the recorded field")
        axes[axis] = row
    result = {
        **stages,
        "status": status,
        "axes": axes,
        "directories": [dict(directory_bytes=d, frames=n) for d, n in sorted(directories.items())],
    }
    if "placement_blank_readings" in source:
        placements = {}
        for key in PLACEMENTS:
            counts = {a: count(source["placement_blank_readings"][key], a) for a in "XYZ"}
            if any(n > 64 * supported for n in counts.values()):
                raise ValueError("Control count exceeds the held-frame field")
            placements[key] = counts
        result["placement_blank_readings"] = placements
    if "partial_x_increment_by_placement" in source:
        extra = {key: count(source["partial_x_increment_by_placement"], key) for key in PLACEMENTS}
        if "placement_blank_readings" not in result or any(
            n > 64 * supported for n in extra.values()
        ):
            raise ValueError("Partial-aperture X count exceeds the matched control exposure")
        result["partial_x_increment_by_placement"] = extra
    return result


def sealed_projection(recording, clocks, seal, read):
    try:
        raw = read(FILENAME)
        if hashlib.sha256(raw).hexdigest() != seal["full/" + FILENAME]:
            raise ValueError("Decision audit differs from its seal")
        return dict(status="available", summary=project(json.loads(raw), recording, clocks))
    except (OSError, ValueError, TypeError, KeyError):
        return dict(status="unavailable")
