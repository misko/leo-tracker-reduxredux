"""Publish quality metrics for sealed historical minute reports, preserving their original seals."""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from tools.rooftop_burst_replay import minute_pyramid, minute_quality  # noqa: E402
from tools.rooftop_burst_replay import sync as clock_sync  # noqa: E402
from tools.rooftop_burst_replay.payload import fields  # noqa: E402


def checked_file(directory, filename, sha256):
    raw = (directory / filename).read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha256:
        raise ValueError(f"digest mismatch for {directory / filename}")
    return json.loads(raw)


def supplement(root, burst, replay_dir=None, *, replay_acquisition=False):
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z(?:-0[123])?", burst):
        raise ValueError("invalid burst identifier")
    report = root / "reports" / burst
    archive = root / "recordings" / burst
    seal = json.loads((report / "sha256.json").read_bytes())
    summary = checked_file(report, "summary.json", seal["summary.json"])
    if "quality.json" in seal:
        return
    state = json.loads((root / "states" / (burst + ".json")).read_bytes())
    source = summary["source"]
    if (
        state["status"] != "verified"
        or state["capture_manifest_sha256"] != source["manifest_sha256"]
    ):
        raise ValueError("summary is not bound to the archived capture")
    receipt = checked_file(archive, "verified.json", source["verified_sha256"])
    if receipt["source_capture_sha256"] != source["manifest_sha256"]:
        raise ValueError("verification receipt is not bound to the archived capture")
    manifest = checked_file(archive, "capture.json", source["manifest_sha256"])
    gain_metrics = minute_pyramid.verified_gain_metrics(manifest, receipt)
    sync = checked_file(report, "synchronization.json", seal["synchronization.json"])
    if sync["source"] != source:
        raise ValueError("synchronization and report sources disagree")
    measured = sync["synchronization"]
    output = root / "reports" / ".quality-v1" / (burst + ".json")
    replay = replay_dir / (burst + ".json") if replay_dir else None
    if output.exists() and not (replay and replay.exists()) and not replay_acquisition:
        return
    pairs, verified_source = fields.read_science(archive)
    if verified_source != source:
        raise ValueError("science IQ and synchronization sources disagree")
    cp = minute_quality.cp_quality(pairs, sample_rate_hz=source["sample_rate_hz"])
    acquisition = None
    if replay and replay.exists():
        replayed = json.loads(replay.read_bytes())
        if replayed["source"] != source:
            raise ValueError("blind replay refers to a different source")
        acquisition = replayed["acquisition"]
    elif replay_acquisition:
        signal = pairs[:, 0].astype("float32") + 1j * pairs[:, 1].astype("float32")
        acquisition = clock_sync.acquisition_diagnostics(signal, source)
    if acquisition is not None:
        if (
            acquisition["target"]["refined_pairs"] != measured["seed_count"]
            or acquisition["wrong_lag"]["refined_pairs"] != measured["seed_wrong_spacing_count"]
            or acquisition["clock"]["coherent_clocks"] != len(measured["tracks"])
        ):
            raise ValueError("blind replay disagrees with the archived synchronization result")
        measured["acquisition"] = acquisition
    ids = []
    for clock in summary["clocks"]:
        name = f"clock-{clock['clock']:02d}-id.json"
        ids.append(checked_file(report, name, seal[name]))
    quality = minute_pyramid.build(receipt, measured, summary["clocks"], ids, cp, gain_metrics)
    payload = {"summary_sha256": seal["summary.json"], "quality": quality}
    output.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, mode="w", delete=False) as temp:
        try:
            json.dump(payload, temp, allow_nan=False, separators=(",", ":"))
            temp.flush()
            os.fsync(temp.fileno())
            os.chmod(temp.name, 0o640)
            if acquisition is not None:
                os.replace(temp.name, output)
            else:
                # A concurrent raw replay may already have published richer diagnostics.
                with suppress(FileExistsError):
                    os.link(temp.name, output)
        finally:
            Path(temp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/srv/bulk/leo/rooftop-minute"))
    parser.add_argument("--replay-dir", type=Path)
    parser.add_argument(
        "--replay-acquisition",
        action="store_true",
        help="remeasure the blind-search peaks and clock candidate groups",
    )
    parser.add_argument("ids", nargs="*")
    args = parser.parse_args()
    if args.root.resolve().is_relative_to("/mnt/qnap01"):
        parser.error("QNAP is read-only")
    names = args.ids or sorted(
        p.parent.name for p in (args.root / "reports").glob("*/summary.json")
    )
    for name in names:
        supplement(args.root, name, args.replay_dir, replay_acquisition=args.replay_acquisition)
