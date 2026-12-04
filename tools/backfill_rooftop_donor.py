"""Publish an immutable donor-ID supplement for explicitly named, sealed rooftop reports."""

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO), str(REPO / "src")]
from leo.contracts.starlink_frequency import channel_from_id_if  # noqa: E402
from tools import analyze_minute_burst as worker  # noqa: E402
from tools.rooftop_burst_replay import minute_fields, recovery_report  # noqa: E402

SCHEMA = "leo.rooftop-donor-supplement/v1"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def checked(path, digest):
    raw = path.read_bytes()
    if path.is_symlink() or sha(raw) != digest:
        raise ValueError(f"mismatched or unsealed source: {path}")
    return raw


def verify_existing(path, summary_sha, manifest):
    if path.is_symlink():
        raise ValueError(f"refusing an indirect supplement: {path}")
    try:
        obj = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    if (
        obj.get("schema") != SCHEMA
        or obj.get("summary_sha256") != summary_sha
        or obj.get("evidence", {}).get("schema") != "leo.rooftop-donor-evidence/v1"
        or obj["evidence"].get("manifest_sha256") != manifest
        or obj.get("evidence_sha256") != sha(canonical(obj["evidence"]))
    ):
        raise ValueError(f"existing immutable supplement does not match report: {path}")
    return obj


def publish(path, envelope):
    path.parent.mkdir(exist_ok=True)
    if path.parent.is_symlink() or path.parent.resolve().is_relative_to("/mnt/qnap01"):
        raise ValueError(f"invalid supplement destination: {path.parent}")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            temp.write(canonical(envelope) + b"\n")
            temp.flush()
            os.fchmod(temp.fileno(), 0o640)
            os.fsync(temp.fileno())
            try:
                os.link(temp.name, path)
            except FileExistsError:
                existing = verify_existing(
                    path, envelope["summary_sha256"], envelope["evidence"]["manifest_sha256"]
                )
                if existing != envelope:
                    raise ValueError(
                        "concurrent donor supplement produced different evidence"
                    ) from None
                return
            d = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(d)
            finally:
                os.close(d)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def original_data(reader, track, rows, rate):
    """Rebuild only matched displacement plans; preserve earlier recorded slot eligibility."""
    slots = track["slots"]
    if len(slots) != len(rows):
        raise ValueError("sealed slot tables have different lengths")
    starts = []
    eligible = np.zeros(len(slots), dtype=bool)
    for i, (s, r) in enumerate(zip(slots, rows, strict=True)):
        event = s["target"]
        accepted = bool(event and event["accepted"])
        if (
            s["slot"] != i
            or int(r["slot"]) != i
            or r["accepted"] != str(accepted)
            or r["eligible"] not in ("False", "True")
        ):
            raise ValueError("frame-table slot or frame acceptance disagrees with synchronization")
        if accepted:
            start = event["sample_index"]
            if (
                abs(float(r["time_ms"]) * rate / 1000 - start) > 1e-4
                or float(r["cfo_hz"]) != event["cfo_hz"]
            ):
                raise ValueError("frame-table start or CFO differs from sealed synchronization")
            starts.append(start)
        if r["eligible"] == "True":
            if not accepted or r["clipped"] != "False":
                raise ValueError("unaccepted or clipped frame recorded as eligible")
            eligible[i] = True
    lo, hi = (
        int(worker.fields.T.min()) - minute_fields.HALF_WIDTH,
        int(worker.fields.T.max()) + minute_fields.HALF_WIDTH,
    )
    plan = minute_fields.xyz.soft.window_plan(
        starts, len(reader.samples), rate, num_blocks=1, aperture=(lo, hi)
    )
    clean = minute_fields.xyz.clean_apertures(plan, reader.rails)
    selected = [slots[i]["target"]["sample_index"] for i in np.flatnonzero(eligible)]
    # Keep original random group membership. Some historical payload apertures
    # cannot supply a clean pair of controls under this reader.
    shifts = np.full((len(selected), 2), np.nan)
    for index, start in enumerate(selected):
        if start in clean:
            shifts[index] = clean[start][1]
    return dict(
        eligible=eligible,
        control_shifts=shifts,
    )


def replay(root, name, report, seal, summary):
    burst = root / "recordings" / name
    pairs, source = worker.fields.read_science(burst)
    verified_summary = worker.verify_report(report, source)
    if summary != verified_summary:
        raise ValueError("sealed summary changed during donor replay")

    def load(name):
        return json.loads(checked(report / name, seal[name]))

    sync = load("synchronization.json")
    if sync["source"] != source:
        raise ValueError("unbound synchronization evidence")
    tracks = sync["synchronization"]["tracks"]
    if len(tracks) != len(summary["clocks"]):
        raise ValueError("clock counts differ between summary and synchronization")
    reader = worker.FractionalFields(
        pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32"), pairs, source, burst
    )
    channel = channel_from_id_if(source["center_hz"])
    clocks = []
    for n, (clock, track) in enumerate(zip(summary["clocks"], tracks, strict=True), 1):
        stem = f"clock-{n:02d}"
        original = load(stem + "-id.json")
        if (clock["clock"], clock["id_decision"], clock["low15"], clock["confirmed_id"]) != (
            n,
            original["status"],
            original["low15"],
            original["low16"],
        ):
            raise ValueError("ID ledger disagrees with the original clock summary")
        pooled = recovery_report.pooled_identity(dict(original=original), timing_only=False)
        recovery_name = stem + "-recovery.json"
        if recovery_name in seal:
            later = load(recovery_name)
            if (
                later["manifest_sha256"] != source["manifest_sha256"]
                or later["clock"] != n
                or later["origin"] != "strict"
            ):
                raise ValueError("newer ID ledger is bound to a different clock")
            pooled = recovery_report.pooled_identity(
                dict(original=original, later=later["pooled_id_ledger"], underlying=pooled),
                timing_only=False,
            )
        rows = list(
            csv.DictReader(
                checked(report / (stem + "-frames.csv"), seal[stem + "-frames.csv"])
                .decode()
                .splitlines()
            )
        )
        data = original_data(reader, track, rows, source["sample_rate_hz"])
        if int(data["eligible"].sum()) != clock["eligible_frames"]:
            raise ValueError("eligible rows disagree with sealed clock count")
        clocks.append(
            recovery_report.donor_clock(
                reader, tracks, data, burst, source, channel, n, original, pooled
            )
        )
    return recovery_report.donor_evidence(burst, source, channel, clocks)


def supplement(root, name):
    if not re.fullmatch(r"\d{8}T\d{6}Z-0[123]", name):
        raise ValueError("expected one explicit scheduled triplet window ID")
    root = Path(root).resolve()
    report = root / "reports" / name
    output = root / "reports" / ".donor-id-v1" / (name + ".json")
    if output.parent.resolve().is_relative_to("/mnt/qnap01"):
        raise ValueError("QNAP is read-only")
    seal = json.loads((report / "sha256.json").read_bytes())
    summary_sha = seal["summary.json"]
    summary = json.loads(checked(report / "summary.json", summary_sha))
    source = summary["source"]
    state = json.loads((root / "states" / (name + ".json")).read_bytes())
    if (
        state["id"] != name
        or state["status"] != "verified"
        or state["capture_manifest_sha256"] != source["manifest_sha256"]
    ):
        raise ValueError("sealed report and verified state disagree")
    burst = root / "recordings" / name
    checked(burst / "capture.json", source["manifest_sha256"])
    receipt = json.loads(checked(burst / "verified.json", source["verified_sha256"]))
    if not receipt["verified"] or receipt["source_capture_sha256"] != source["manifest_sha256"]:
        raise ValueError("recording receipt and sealed report disagree")
    existing = verify_existing(output, summary_sha, source["manifest_sha256"])
    if "donor-evidence.json" in seal:
        native = json.loads(checked(report / "donor-evidence.json", seal["donor-evidence.json"]))
        if native.get("manifest_sha256") != source["manifest_sha256"] or (
            existing and existing["evidence"] != native
        ):
            raise ValueError("native and supplementary donor evidence disagree")
        return "already_native"
    if existing is not None:
        return "already_supplemented"
    evidence = replay(root, name, report, seal, summary)
    envelope = dict(
        schema=SCHEMA,
        summary_sha256=summary_sha,
        evidence_sha256=sha(canonical(evidence)),
        evidence=evidence,
    )
    publish(output, envelope)
    return "supplemented"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/srv/bulk/leo/rooftop-minute"))
    parser.add_argument("ids", nargs="+", metavar="BURST_ID")
    args = parser.parse_args()
    for name in args.ids:
        print(name, supplement(args.root, name), flush=True)
