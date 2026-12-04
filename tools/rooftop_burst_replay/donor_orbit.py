"""Check RF-proposed spacecraft numbers against a pre-capture catalog at the recording site."""

import hashlib
import json
import re
from pathlib import Path

import numpy as np

from leo.operations.tle_archive import TleArchiveReader
from leo.sky.frames import (
    ecef_to_enu_matrix,
    geodetic_to_ecef_km,
    greenwich_mean_sidereal_time_rad,
    julian_day_from_utc_ns,
    look_angles,
    teme_to_ecef,
)
from leo.sky.propagation import parse_element_sets, propagate_grid
from leo.sky.sampling import SamplingGrid
from tools.rooftop_burst_replay.orbit_feasibility import MAX_AGE_NS

SITE = Path(__file__).resolve().parents[2] / "deploy/station/gauss-r20-roof-20260926-v1.json"
ARCHIVE = Path("/var/lib/leo/tle")


def classify(word, aliases):
    """A crossing or unknown alias prevents identification throughout the capture."""
    if not aliases or any(a.get("status") != "evaluated" for a in aliases):
        return dict(status="unavailable", norad=None)
    possible = [a for a in aliases if a["max_elevation_deg"] >= 0]
    if not possible:
        return dict(status="not_visible", norad=None)
    if len(possible) == 1 and possible[0]["min_elevation_deg"] > 0:
        only = possible[0]
        if only["spacecraft_number"] % 65536 == word:
            return dict(status="unique_visible", norad=only["norad"])
        return dict(status="not_visible", norad=None)
    return dict(status="ambiguous", norad=None)


def evaluate(catalog, words, start, end, site):
    requested = {word & 32767 for word in words}
    epochs = catalog.element_epoch_utc_ns()
    records = {}
    for i, name in enumerate(catalog.names):
        m = re.fullmatch(r"STARLINK[- ](\d+)", name.strip(), re.IGNORECASE)
        if m is None or (int(m[1]) & 32767) not in requested:
            continue
        key = (int(m[1]), catalog.satellite_numbers[i])
        records.setdefault(key, []).append(i)
    by_alias = {suffix: [] for suffix in requested}
    times = (start, start + (end - start) // 2, end)
    grid = SamplingGrid(times, 1, (end - start) / 2e9)
    observer = geodetic_to_ecef_km(
        site["latitude_deg"], site["longitude_deg"], site["altitude_m"] or 0.0
    )
    rotation = ecef_to_enu_matrix(site["latitude_deg"], site["longitude_deg"])
    gmst = greenwich_mean_sidereal_time_rad(*julian_day_from_utc_ns(times))
    for (number, norad), indices in records.items():
        a = dict(spacecraft_number=number, norad=norad, status="no_fresh_prearm_elements")
        by_alias[number & 32767].append(a)
        valid = [i for i in indices if 0 < start - epochs[i] <= MAX_AGE_NS]
        if not valid:
            continue
        i = max(valid, key=epochs.__getitem__)
        state = propagate_grid(catalog, grid, [i])
        a.update(status="propagation_failed", element_epoch_utc_ns=int(epochs[i]))
        if state.usable[0]:
            pos, vel = teme_to_ecef(state.position_teme_km[0], state.velocity_teme_km_s[0], gmst)
            elevation = look_angles(pos, vel, observer, rotation)[1]
            if np.isfinite(elevation).all():
                a.update(
                    status="evaluated",
                    min_elevation_deg=float(min(elevation)),
                    max_elevation_deg=float(max(elevation)),
                )
    return {
        str(w): dict(**classify(w, by_alias[w & 32767]), aliases=by_alias[w & 32767])
        for w in sorted(words)
    }


def receipts(burst, source, words, *, station_file=SITE, archive=None):
    if not words:
        return {}
    provenance = {}
    try:
        bracket = json.loads((burst / "host-utc-bracket.json").read_bytes())
        if bracket["source_capture_sha256"] != source["manifest_sha256"]:
            raise ValueError("time bracket does not match RF manifest")
        start, end = bracket["before_arm_utc_ns"], bracket["after_acquisition_close_utc_ns"]
        if not (isinstance(start, int) and isinstance(end, int) and 0 < start < end):
            raise ValueError("invalid capture bracket")
        verified = (burst / "verified.json").read_bytes()
        if hashlib.sha256(verified).hexdigest() != source["verified_sha256"]:
            raise ValueError("unverified receiver serial")
        site_raw = station_file.read_bytes()
        site = json.loads(site_raw)
        if (
            site["radio_serial"] != json.loads(verified)["serial"]
            or not site["valid_from_utc_ns"] <= start < end <= site["valid_until_utc_ns"]
        ):
            raise ValueError("station authority does not cover capture")
        provenance = dict(
            station_sha256=hashlib.sha256(site_raw).hexdigest(),
            station_revision=site["revision"],
            height_assumed_zero=site["altitude_m"] is None,
            before_arm_utc_ns=start,
            after_close_utc_ns=end,
        )
        archive = archive if archive is not None else TleArchiveReader(ARCHIVE)
        ref = archive.select_latest_before(start, "space-track")
        provenance.update(catalog_sha256=ref.sha256, collected_utc_ns=ref.collected_utc_ns)
        if not (0 < start - ref.collected_utc_ns <= MAX_AGE_NS):
            raise ValueError("catalog outside pre-arm freshness window")
        matches = evaluate(parse_element_sets(archive.read(ref)), words, start, end, site)
        return {k: dict(**v, **provenance) for k, v in matches.items()}
    except (KeyError, OSError, RuntimeError, ValueError) as exc:
        return {
            str(w): dict(status="unavailable", norad=None, reason=str(exc), **provenance)
            for w in sorted(words)
        }
