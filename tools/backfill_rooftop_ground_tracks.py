"""Add ground-track maps to existing sealed FULLSAMP05 reports without re-decoding IQ."""

import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from leo.contracts import rooftop_ground_tracks as contract  # noqa: E402
from tools.rooftop_burst_replay import ground_track_report, profile_source  # noqa: E402

BURST = re.compile(r"[0-9]{8}T[0-9]{6}Z(?:-0[123])?")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checked(path, sha):
    data = path.read_bytes()
    if path.is_symlink() or digest(data) != sha:
        raise ValueError(f"Source digest mismatch at {path}")
    return json.loads(data)


def verify_maps(path, burst, clocks, assets, *, supplement):
    if contract.MANIFEST not in assets:
        raise ValueError("Map supplement lacks a ground-track manifest")
    manifest = checked(path / contract.MANIFEST, assets[contract.MANIFEST])
    needed = contract.required_files(burst, clocks, manifest)
    listed = set(assets) if supplement else {name for name in assets if contract.is_map_file(name)}
    if needed != listed:
        raise ValueError("Ground-track file set differs from its manifest")
    for row in manifest["clocks"]:
        key = "full/" + row["json"]
        doc = checked(path / key, assets[key])
        if (doc["schema"], doc["recording"], doc["clock"], doc["status"]) != (
            "leo.rooftop-ground-track-clock/v1",
            burst,
            row["clock"],
            row["status"],
        ):
            raise ValueError("Ground-track trajectory belongs to a different clock")
        if row["status"] in contract.MAPPED:
            for label in ("global_png", "local_png"):
                key = "full/" + row[label]
                target = path / key
                if target.is_symlink() or digest(target.read_bytes()) != assets[key]:
                    raise ValueError("Map figure digest mismatch")


def verify_existing(path, burst, clocks, seal):
    document = json.loads((path / "bundle.json").read_bytes())
    contract.verify_binding(burst, seal, document)
    verify_maps(path, burst, clocks, document["artifacts"], supplement=True)


def supplement(root, burst):
    if not BURST.fullmatch(burst) or root.resolve().is_relative_to("/mnt/qnap01"):
        raise ValueError("Invalid local rooftop report request")
    report = root / "reports" / burst
    archive = root / "recordings" / burst
    if not (report / "sha256.json").is_file() and not (report / "full/fullsamp05.json").is_file():
        return "other_profile"
    seal = json.loads((report / "sha256.json").read_bytes())
    summary = checked(report / "summary.json", seal["summary.json"])
    if summary.get("schema") != "leo.rooftop-second-fullsamp/v3":
        return "other_profile"
    full = summary["views"]["full"]
    if full["algorithm_name"] != "FULLSAMP05" or "full/fullsamp05.json" not in seal:
        raise ValueError("FULLSAMP05 profile differs from its sealed algorithm")
    if contract.MANIFEST in seal:
        verify_maps(report, burst, full["clocks"], seal, supplement=False)
        return "native"
    parent = root / "reports/.ground-tracks-v1"
    dest = parent / burst
    if dest.exists():
        verify_existing(dest, burst, full["clocks"], seal)
        return "existing"
    parent.mkdir(exist_ok=True)
    source = summary["source"]
    state = json.loads((root / "states" / (burst + ".json")).read_bytes())
    if (
        state["status"] != "verified"
        or state["capture_manifest_sha256"] != source["manifest_sha256"]
    ):
        raise ValueError("Report source differs from verified capture state")
    primary = checked(report / "full/fullsamp.json", seal["full/fullsamp.json"])
    velocity = checked(
        report / "full/velocity-diagnostics.json", seal["full/velocity-diagnostics.json"]
    )
    if (
        primary["source"]["manifest_sha256"] != source["manifest_sha256"]
        or velocity["source_capture_sha256"] != source["manifest_sha256"]
        or velocity["recording"] != burst
    ):
        raise ValueError("Map inputs belong to different science intervals")
    orbit_rows = {row["clock"]: row["orbit"] for row in velocity["clocks"]}
    if (
        len(orbit_rows) != len(velocity["clocks"])
        or set(orbit_rows) != {c["clock"] for c in primary["clocks"]}
        or [c["clock"] for c in primary["clocks"]] != [c["clock"] for c in full["clocks"]]
    ):
        raise ValueError("Orbit rows differ from measured clock roster")
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=parent) as temp:
        stage = Path(temp) / burst
        output = stage / "full"
        output.mkdir(parents=True)
        ground_track_report.publish(
            output,
            archive,
            primary,
            orbit_rows,
            catalog_reader=profile_source.fleet.read_pinned_catalog,
            motion_reader=lambda name: checked(report / "full" / name, seal["full/" + name]),
        )
        assets = {f"full/{p.name}": digest(p.read_bytes()) for p in output.iterdir()}
        ground_track_report.write_json(
            stage / "bundle.json",
            dict(
                schema=contract.SUPPLEMENT_SCHEMA,
                recording=burst,
                summary_sha256=seal["summary.json"],
                parent_seal_sha256=contract.parent_seal_hash(seal),
                artifacts=assets,
            ),
        )
        verify_existing(stage, burst, full["clocks"], seal)
        try:
            stage.rename(dest)
        except OSError:
            if not dest.is_dir():
                raise
            verify_existing(dest, burst, full["clocks"], seal)
    return "published"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/srv/bulk/leo/rooftop-minute"))
    parser.add_argument("burst", nargs="*")
    args = parser.parse_args()
    bursts = args.burst or sorted(
        p.name for p in (args.root / "reports").iterdir() if BURST.fullmatch(p.name)
    )
    failed = False
    for burst in bursts:
        try:
            status = supplement(args.root, burst)
            if status != "other_profile":
                print(burst, status, flush=True)
        except (OSError, ValueError, KeyError, RuntimeError) as exc:
            print(f"{burst} failed: {exc}", file=sys.stderr, flush=True)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
