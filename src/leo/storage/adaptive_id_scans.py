"""Read-only access to published adaptiveID reports beside their paired captures."""

import hashlib
import json
import re
from pathlib import Path

RUN_ID = r"adaptive-id-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}"
DOPPLER_PLOT = "adaptid03-doppler.png"
PLOTS = frozenset(
    (
        "timeline.png",
        "yield.png",
        "adaptid01-bits.png",
        "adaptid01-phase.png",
        "adaptid02-bits.png",
        "adaptid02-phase.png",
        DOPPLER_PLOT,
        "edge-doppler.png",
        "candidate-timing.png",
        "cadence.png",
    )
)
DOWNLOADS = frozenset((
    "adaptid01-evidence.json.gz", "adaptid02-evidence.json.gz", "candidate-witnesses.csv",
    "per-receiver-words.csv", "native-visits.csv", "edge-lanes.csv", "edge-id-yield.csv",
))
SUMMARY_KEYS = (
    "run_id",
    "started_at",
    "status",
    "bank",
    "edge",
    "selection_mode",
    "sample_rate_hz",
    "rf_bandwidth_hz",
    "edge_ms",
    "id_ms",
    "gain_db",
    "totals",
)


class AdaptiveIdScanStore:
    def __init__(self, bulk_root: Path):
        self.root = bulk_root / "rooftop-minute" / "adaptive-id"

    def _file(self, run_id: str, name: str) -> Path:
        if not re.fullmatch(RUN_ID, run_id):
            raise FileNotFoundError(run_id)
        folder = self.root / run_id
        path = folder / name
        if folder.is_symlink() or path.is_symlink() or not path.is_file():
            raise FileNotFoundError(name)
        return path

    def detail(self, run_id: str) -> dict:
        report = json.loads(self._file(run_id, "report.json").read_bytes())
        if (
            report["schema"] not in {"leo.adaptive-id-report/v1", "leo.adaptive-id-report/v2", "leo.adaptive-id-report/v3"}
            or report["run_id"] != run_id
        ):
            raise ValueError("adaptiveID report identity mismatch")
        if report["schema"] == "leo.adaptive-id-report/v3":
            if report["algorithm"] != "ADAPTID04" or (report["status"] == "complete" and not report.get("native")):
                raise ValueError("invalid native adaptiveID report")
            return report
        try:
            path = self._file(run_id, "adaptid03-doppler.json")
        except FileNotFoundError:
            return report
        publication = json.loads(path.read_bytes())
        if (
            publication["schema"] != "leo.adaptid03-doppler/v1"
            or publication["run_id"] != run_id
            or publication["source_manifest_sha256"] != report["source_manifest_sha256"]
            or not re.fullmatch("[0-9a-f]{64}", publication["png_sha256"])
        ):
            raise ValueError("ADAPTID03 Doppler plot does not match the scan")
        report["artifacts"] = [DOPPLER_PLOT, *report["artifacts"]]
        report["artifact_sha256"][DOPPLER_PLOT] = publication["png_sha256"]
        return report

    def page(self, limit: int, before: str | None = None) -> dict:
        try:
            keys = sorted(
                (
                    entry.name
                    for entry in self.root.iterdir()
                    if re.fullmatch(RUN_ID, entry.name) and (before is None or entry.name < before)
                ),
                reverse=True,
            )
        except FileNotFoundError:
            keys = []
        items = []
        for key in keys:
            try:
                report = self.detail(key)
            except FileNotFoundError:
                # The publisher seals report.json after the last PNG.
                continue
            if len(items) == limit:
                return {"items": items, "next_before": items[-1]["run_id"]}
            summary = {name: report[name] for name in SUMMARY_KEYS}
            if "algorithm" in report:
                summary["algorithm"] = report["algorithm"]
            if "receiver_ids" in report:
                summary["receiver_ids"] = report["receiver_ids"]
            if report.get("native"):
                evidence = report["native"]["id"]
                summary["native_summary"] = {
                    key: evidence[key] for key in ("repeated_candidate_count", "heldout_candidate_count")
                }
            items.append(summary)
        return {"items": items, "next_before": None}

    def artifact(self, run_id: str, name: str) -> bytes:
        if name not in PLOTS and name not in DOWNLOADS:
            raise FileNotFoundError(name)
        report = self.detail(run_id)
        listing = "downloads" if name in DOWNLOADS else "artifacts"
        if name not in report.get(listing, []):
            raise FileNotFoundError(name)
        content = self._file(run_id, name).read_bytes()
        if hashlib.sha256(content).hexdigest() != report["artifact_sha256"][name]:
            raise ValueError("adaptiveID artifact differs from the published report")
        return content
