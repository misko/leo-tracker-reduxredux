"""Publish a scan's line-of-sight products and recover late arrivals from the station archive."""

import csv
import hashlib
import json
import os
import re
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from leo.contracts import rooftop_los_metrics as contract
from leo.contracts.digests import canonical_digest
from tools.rooftop_burst_replay import los_metrics, los_plots, second_orbit

BURST = re.compile(r"[0-9]{8}T[0-9]{6}Z-0[123]")
QUEUE = "los-pending-v1"
VELOCITY = "full/velocity-diagnostics.json"
PRIMARY = "full/fullsamp.json"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path, expected=None):
    if path.is_symlink():
        raise ValueError("Unexpected symbolic link in LOS input")
    raw = path.read_bytes()
    if expected is not None and digest(raw) != expected:
        raise ValueError(f"LOS input digest mismatch: {path.name}")
    return json.loads(raw)


def epoch(source, recording):
    """Attach instrument-bounded capture UTC even when there are no frame clocks."""
    source = dict(source)
    try:
        bounds = source.get("causal_fleet_context", {}).get("request", {})
        bracket = read(recording / "host-utc-bracket.json", bounds.get("utc_bracket_sha256"))
        if bracket["source_capture_sha256"] != source["manifest_sha256"]:
            raise ValueError("LOS time bracket differs from capture")
        capture = read(recording / "capture.json", source["manifest_sha256"])
        lo, hi, method = second_orbit.midpoint_bracket(
            capture, bracket["before_arm_utc_ns"], bracket["after_acquisition_close_utc_ns"]
        )
        if lo > hi:
            raise ValueError("Invalid LOS capture UTC bounds")
        source.update(
            midpoint_utc_ns=(lo + hi) // 2,
            midpoint_bounds_utc_ns=[lo, hi],
            midpoint_method=method
            if bounds.get("utc_bracket_sha256")
            else "unsealed_host_bracket_" + method,
            time_uncertainty_s=(hi - lo) / 2e9,
        )
    except FileNotFoundError:
        pass  # Standalone verified recordings can lack a station UTC receipt.
    return source


def inputs(folder, name, seal):
    full = read(folder / PRIMARY, seal[PRIMARY])
    diag = read(folder / VELOCITY, seal[VELOCITY])
    if (
        diag["recording"] != name
        or diag["source_capture_sha256"] != full["source"]["manifest_sha256"]
        or [c["clock"] for c in diag["clocks"]] != [c["clock"] for c in full["clocks"]]
    ):
        raise ValueError("LOS measures do not match the scan or acquired clock roster")
    return diag, full["source"]


def awaiting_report(root, name):
    if (root / "reports" / name / "sha256.json").is_file():
        return False
    try:
        return read(root / "work" / (name + ".json")).get("status") != "analysis_failed"
    except FileNotFoundError:
        return True


def history(root, name, diag):
    previous, pending, used, rejected = [], [], {}, []
    if root is None or not BURST.fullmatch(name):
        return previous, dict(status="archive_unavailable", pending=[], inputs={}, rejected=[])
    associated = {"position_candidate", "id_confirmed"}
    if not any(c["orbit"].get("status") in associated for c in diag["clocks"]):
        return previous, dict(status="no_associated_clock", pending=[], inputs={}, rejected=[])
    # Directory timestamps mark the triplet, not the RF epoch. The extra two minutes
    # cover acquisition overhead and within-triplet spacing. Math applies exact UTC gates.
    grouped = datetime.strptime(name.split("-")[0], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    lower = (grouped - timedelta(minutes=17)).strftime("%Y%m%dT%H%M%SZ")
    with os.scandir(root / "recordings") as entries:
        nearby = sorted(
            e.name
            for e in entries
            if lower <= e.name < name
            and BURST.fullmatch(e.name)
            and e.is_dir(follow_symlinks=False)
        )
    for other in nearby:
        folder = root / "reports" / other
        try:
            if not (folder / "sha256.json").exists():
                if awaiting_report(root, other):
                    pending.append(other)
                else:
                    rejected.append(
                        dict(recording=other, reason="prior_analysis_failed_at_publication")
                    )
                continue
            seal = read(folder / "sha256.json")
            if VELOCITY not in seal or PRIMARY not in seal:
                continue
            native, source = inputs(folder, other, seal)
            if any(c["orbit"].get("status") in associated for c in native["clocks"]):
                los_metrics.validate_source(native, source)
                previous.append((native, source))
                used[other] = {
                    "diagnostics_sha256": seal[VELOCITY],
                    "fullsamp_sha256": seal[PRIMARY],
                }
        except (OSError, KeyError, TypeError, ValueError) as exc:
            rejected.append(dict(recording=other, reason=str(exc)))
    return previous, dict(
        status="pending" if pending else "partial" if rejected else "complete",
        pending=pending,
        inputs=used,
        rejected=rejected,
    )


def csv_rows(doc):
    shared = {
        k: doc[k]
        for k in (
            "recording",
            "algorithm_name",
            "channel",
            "tuning",
            "serial",
            "sky_frequency_hz",
            "sample_rate_hz",
            "source_capture_sha256",
            "midpoint_utc_ns",
            "time_uncertainty_s",
        )
    }
    shared.update(scan_status=doc["status"], history_status=doc["history"]["status"])
    if not doc["clocks"]:
        yield shared
    for c in doc["clocks"]:
        row = dict(shared, **{k: c.get(k) for k in ("clock", "association", "norad", "name")})
        for k in ("midpoint_utc_ns", "time_uncertainty_s"):
            if c.get(k) is not None:
                row[k] = c[k]
        for sensor, measure in c["measurements"].items():
            for key in ("status", "reason", "samples", "held_samples", "apparent_mps", "cfo_hz"):
                if f"{sensor}_{key}" in contract.CSV_FIELDS:
                    row[f"{sensor}_{key}"] = measure.get(key)
        for key in ("common_frames", "median_delta_hz", "p90_abs_delta_hz"):
            row["carrier_" + key] = c["carrier_agreement"][key]
        for section in ("acceleration", "change", "absolute"):
            for k, v in c[section].items():
                if f"{section}_{k}" in contract.CSV_FIELDS:
                    row[f"{section}_{k}"] = v
        for k in ("previous_recording", "previous_clock", "interval_s"):
            row[k] = c["change"].get(k)
        for k in ("donor_recording", "donor_age_s"):
            row[k] = c["absolute"].get(k)
        yield row


def publish(folder, recording, source, *, root=None, diagnostics=None, defer_if_pending=False):
    diag = diagnostics if diagnostics is not None else read(folder / "velocity-diagnostics.json")
    previous, lookup = history(root, recording.name, diag)
    if defer_if_pending and lookup["pending"]:
        return lookup
    metrics = los_metrics.build(diag, epoch(source, recording), previous=previous)
    metrics["history"] = lookup
    (folder / "los-metrics.json").write_text(json.dumps(metrics, allow_nan=False) + "\n")
    with (folder / "los-metrics.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=contract.CSV_FIELDS)
        w.writeheader()
        w.writerows(csv_rows(metrics))
    los_plots.render(folder, diag, metrics)
    return lookup


def pending_marker(root, name):
    return root / "work" / QUEUE / name


def mark_pending(root, name, pending=()):
    marker = pending_marker(root, name)
    marker.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=marker.parent, delete=False) as f:
        json.dump(list(pending), f)
    os.replace(f.name, marker)


def supplement(root, name):
    """Finish a still-pending native LOS result or backfill an older FULLSAMP05 report once."""
    if not BURST.fullmatch(name) or root.resolve().is_relative_to("/mnt/qnap01"):
        raise ValueError("Expected a local rooftop station and scan ID")
    folder = root / "reports" / name
    if not (folder / "sha256.json").is_file():
        return "pending"
    seal = read(folder / "sha256.json")
    if "full/fullsamp05.json" not in seal:
        return "other_profile"
    parent = root / "reports" / contract.DIRECTORY
    dest = parent / name
    if dest.exists():
        bundle = read(dest / "bundle.json")
        contract.validate_bundle(bundle, name, seal)
        if any(digest((dest / k).read_bytes()) != h for k, h in bundle["assets"].items()):
            raise ValueError("Saved LOS supplement has changed")
        return "existing"
    if (
        contract.MANIFEST in seal
        and not read(folder / contract.MANIFEST, seal[contract.MANIFEST])["history"]["pending"]
    ):
        return "native"
    diag, source = inputs(folder, name, seal)
    parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".los-analysis-", dir=parent) as temp:
        stage = Path(temp) / "report"
        output = stage / "full"
        output.mkdir(parents=True)
        lookup = publish(
            output,
            root / "recordings" / name,
            source,
            root=root,
            diagnostics=diag,
            defer_if_pending=True,
        )
        if lookup["pending"]:
            return "pending"
        assets = {key: digest((stage / key).read_bytes()) for key in contract.ASSETS}
        bundle = dict(
            schema="leo.rooftop-los-supplement/v1",
            recording=name,
            assets=assets,
            summary_sha256=seal["summary.json"],
            parent_seal_sha256=canonical_digest(seal).removeprefix("sha256:"),
        )
        contract.validate_bundle(bundle, name, seal)
        (stage / "bundle.json").write_text(json.dumps(bundle, allow_nan=False) + "\n")
        try:
            stage.rename(dest)
        except OSError:
            if not dest.is_dir():
                raise
            return supplement(root, name)
    return "published"
