#!/opt/leo-xyz/runtime/venv/bin/python -I
"""Read-only station helper for the causal fleet envelope of one bracketed XYZ capture."""

import hashlib
import json
import re
import sys
from pathlib import Path

if __name__ == "__main__":
    # The installed executable and both import roots belong to the root-owned station release.
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / "src"), str(root)]

from leo.operations.tle_archive import TleArchiveReader
from tools.rooftop_burst_replay import orbit_feasibility

ARCHIVE = Path("/var/lib/leo/tle")
NAME = "causal-fleet-envelope.json"
SCHEMA = "leo.rooftop-causal-fleet-envelope/v1"
CATALOG_FAILURES = {
    "catalog_unavailable_or_invalid",
    "catalog_outside_causal_freshness_window",
    "incomplete_or_stale_fleet",
    "incomplete_fleet_propagation",
}


def read_pinned_catalog(bounds, archive=None):
    """Read the digest-verified pre-arm catalog named in an existing station receipt."""
    reader = archive if archive is not None else TleArchiveReader(ARCHIVE)
    ref = reader.select_latest_before(bounds["before_arm_utc_ns"], "space-track")
    if (
        ref.sha256 != bounds["catalog_sha256"]
        or ref.collected_utc_ns != bounds["collected_utc_ns"]
        or not 0
        < bounds["before_arm_utc_ns"] - ref.collected_utc_ns
        <= orbit_feasibility.MAX_AGE_NS
    ):
        raise ValueError("available pre-arm catalog differs from the capture receipt")
    return reader.read(ref)


def validate_request(request):
    hashes = ("source_capture_sha256", "utc_bracket_sha256")
    times = ("before_arm_utc_ns", "after_acquisition_close_utc_ns")
    if (
        type(request) is not dict
        or set(request) != set(hashes + times)
        or any(
            type(request[k]) is not str or not re.fullmatch(r"[0-9a-f]{64}", request[k])
            for k in hashes
        )
        or any(type(request[k]) is not int for k in times)
        or not 0 < request[times[0]] < request[times[1]] < 2**63
    ):
        raise ValueError("expected capture and bracket digests and two ordered UTC nanoseconds")
    return request


def capture_request(directory, manifest_sha256):
    try:
        raw = (directory / "host-utc-bracket.json").read_bytes()
    except FileNotFoundError:
        if (directory / NAME).exists():
            raise ValueError(
                "cannot verify the saved fleet envelope without its UTC bracket"
            ) from None
        return {"source_capture_sha256": manifest_sha256}
    bracket = json.loads(raw)
    if bracket["source_capture_sha256"] != manifest_sha256:
        raise ValueError("fleet time bracket belongs to a different capture")
    return validate_request(dict(bracket, utc_bracket_sha256=hashlib.sha256(raw).hexdigest()))


def bind(request, bounds):
    body = dict(schema=SCHEMA, request=request, envelope=bounds)
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return dict(body, sha256=hashlib.sha256(raw).hexdigest())


def unavailable(request, reason):
    return bind(
        request, dict(status="unavailable", method="causal-starlink-fleet-v1", reason=reason)
    )


def compute(request):
    validate_request(request)
    bounds = orbit_feasibility.fleet_envelope(
        request["before_arm_utc_ns"],
        request["after_acquisition_close_utc_ns"],
        TleArchiveReader(ARCHIVE),
    )
    if bounds["status"] == "unavailable" and bounds["reason"] in CATALOG_FAILURES:
        return unavailable(request, bounds["reason"])
    return bind(request, bounds)


def validate(document, request):
    if document.get("schema") != SCHEMA or document.get("request") != request:
        raise ValueError("fleet envelope belongs to another capture or UTC bracket")
    bounds = document["envelope"]
    if document != bind(request, bounds):
        raise ValueError("fleet envelope content differs from its seal")
    if bounds.get("status") == "unavailable" and bounds.get("reason") in CATALOG_FAILURES:
        if document != unavailable(request, bounds["reason"]):
            raise ValueError("unavailable fleet envelope must not contain orbital measurements")
        return document
    first = request["before_arm_utc_ns"]
    if (
        bounds.get("status") != "available"
        or bounds.get("method") != "causal-starlink-fleet-v1"
        or bounds.get("frame") != "rotating ECEF"
        or bounds.get("before_arm_utc_ns") != first
        or bounds.get("evaluation_utc_ns")
        != (first + request["after_acquisition_close_utc_ns"]) // 2
        or not 0 < first - bounds["collected_utc_ns"] <= orbit_feasibility.MAX_AGE_NS
        or not re.fullmatch(r"[0-9a-f]{64}", bounds["catalog_sha256"])
        or bounds["propagated_spacecraft"] < orbit_feasibility.MIN_FLEET
        or not 0 < bounds["radius_floor_m"] < bounds["radius_limit_m"]
        or not 0 < bounds["speed_floor_mps"] < bounds["speed_limit_mps"]
        or not 0 < bounds["radial_speed_limit_mps"] <= bounds["speed_limit_mps"]
    ):
        raise ValueError("invalid or noncausal fleet envelope")
    return document


def read(directory, manifest_sha256):
    request = capture_request(directory, manifest_sha256)
    if "before_arm_utc_ns" not in request:
        return unavailable(request, "missing_capture_time_bracket")
    path = directory / NAME
    try:
        document = json.loads(path.read_bytes())
    except FileNotFoundError:
        document = compute(request)
    return validate(document, request)


def main():
    # No pathname, executable, archive selector, output destination or Python environment
    # is accepted from the station operator. Standard output contains fleet aggregates.
    raw = sys.stdin.buffer.read(1025)
    if len(sys.argv) != 1 or len(raw) > 1024:
        raise ValueError("expected one small request on stdin")
    print(json.dumps(compute(json.loads(raw)), allow_nan=False))


if __name__ == "__main__":
    main()
