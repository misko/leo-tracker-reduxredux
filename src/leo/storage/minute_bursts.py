"""Read the minute recorder's published state, verified IQ and atomic analysis bundles."""

import hashlib
import json
import re
import time
from pathlib import Path

from leo.contracts.starlink_frequency import channel_from_id_if
from leo.storage.errors import PathConfinementError
from leo.storage.uri import confined_path

BURST_ID = r"[0-9]{8}T[0-9]{6}Z(?:-0[123])?"
ARTIFACT_NAME = r"[a-z0-9][a-z0-9_.-]{0,95}\.(?:png|csv|json)"
_SUMMARY_KEYS = (
    "clock_count",
    "accepted_frames",
    "eligible_frames",
    "confirmed_ids",
    "stable_x_bits",
    "xy_motion",
    "velocity_prior",
)


def _verified_channel(actual_if_hz):
    if type(actual_if_hz) is int:
        try:
            return channel_from_id_if(actual_if_hz)
        except ValueError:
            pass
    return None


class MinuteBurstStore:
    def __init__(self, root: Path):
        self.root = root.absolute()

    def _file(self, *parts: str) -> Path:
        try:
            return confined_path(self.root, self.root.joinpath(*parts), must_exist=True)
        except PathConfinementError as exc:
            raise ValueError("invalid published path") from exc

    def _json(self, *parts: str):
        try:
            return json.loads(self._file(*parts).read_bytes())
        except FileNotFoundError:
            return None

    def schedule(self):
        control = self._json("control.json")
        if control is None:
            return {"enabled": False, "active": False, "expires_utc_ns": None}
        expiry = control["expires_utc_ns"]
        return {
            **control,
            "active": control["enabled"] and (expiry is None or time.time_ns() < expiry),
        }

    def _quality(self, burst, report, detail):
        asset = next((a for a in report.get("artifacts", []) if a["name"] == "quality.json"), None)
        if asset:
            raw = self._file("reports", burst, "quality.json").read_bytes()
            if (
                len(raw) != asset["byte_count"]
                or hashlib.sha256(raw).hexdigest() != asset["sha256"]
            ):
                raise ValueError("quality artifact differs from publication")
            quality = json.loads(raw)
        else:
            # Historical quality is an independent supplement to the sealed science report.
            extra = self._json("reports", ".quality-v1", burst + ".json")
            if extra is None:
                return None
            summary = self._file("reports", burst, "summary.json").read_bytes()
            if hashlib.sha256(summary).hexdigest() != extra["summary_sha256"]:
                raise ValueError("quality supplement refers to a different report")
            quality = extra["quality"]
        if quality["schema"] != "leo.rooftop-minute-quality/v1" or (
            quality["manifest_sha256"] != report["source"]["manifest_sha256"]
        ):
            raise ValueError("quality metrics refer to a different recording")
        public = ("rf_dbfs", "preamble_sinr_db", "seed_pairs", "diagnosis")
        if detail:
            return quality
        return {key: quality[key] for key in public}

    def _entry(self, burst: str, *, detail: bool):
        if not re.fullmatch(BURST_ID, burst):
            raise FileNotFoundError(burst)
        state = self._json("states", burst + ".json")
        if state is None:
            raise FileNotFoundError(burst)
        if state["id"] != burst:
            raise ValueError("capture state identity mismatch")
        status = state["status"]
        report = work = None
        receipt = None
        if status == "verified":
            receipt = self._json("recordings", burst, "verified.json")
            if receipt and receipt["source_capture_sha256"] != state["capture_manifest_sha256"]:
                raise ValueError("verified recording receipt differs from capture state")
            report = self._json("reports", burst, "summary.json")
            if report is None:
                work = self._json("work", burst + ".json")
                status = work["status"] if work else "pending_analysis"
            else:
                if report["source"]["manifest_sha256"] != state["capture_manifest_sha256"]:
                    raise ValueError("published report and verified capture differ")
                status = report["status"]
        actual_if_hz = (receipt or {}).get("actual_if_hz")
        result = {
            "id": burst,
            "scheduled_utc_ns": state["scheduled_utc_ns"],
            "status": status,
            "capture_status": state["status"],
            "attempts": state["attempts"],
            "cycle_id": state.get("cycle_id"),
            "window_index": state.get("window_index"),
            "capture_mode": state.get("capture_mode"),
            "plan_id": state.get("plan_id"),
            "plan_ordinal": state.get("plan_ordinal"),
            "planned_channel": state.get("planned_channel"),
            "planned_if_hz": state.get("planned_if_hz"),
            "channel": _verified_channel(actual_if_hz),
            "actual_if_hz": actual_if_hz,
            "planned_gain_mode": state.get("planned_gain_mode"),
            "planned_manual_gain_db": state.get("planned_manual_gain_db"),
            "gain_mode": (receipt or {}).get("gain_mode"),
            "manual_gain_db": (receipt or {}).get("manual_gain_db"),
            "previous_gap_samples": state.get("previous_gap_samples"),
            "previous_gap_host_bracket_ns": state.get("previous_gap_host_bracket_ns"),
            "message": (work or {}).get("error")
            or (report or {}).get("reason")
            or state.get("detail"),
            **{key: report[key] for key in _SUMMARY_KEYS if report and key in report},
        }
        if report:
            result["quality"] = self._quality(burst, report, detail)
        if detail:
            result["capture_state"] = state
            result["report"] = report
            result["recording"] = None
            if state["status"] == "verified":
                if not receipt:
                    raise ValueError("verified recording receipt differs from capture state")
                frames = receipt["frames"]
                result["recording"] = {
                    **{
                        k: receipt[k]
                        for k in (
                            "sample_rate_hz",
                            "actual_if_hz",
                            "rf_bandwidth_hz",
                            "samples_per_rx",
                            "iq_bytes",
                            "gain_mode",
                        )
                    },
                    "science_files": [f"frame-{i:04d}.ci16" for i in range(frames)],
                    "witness_file": receipt["witness"]["iq_file"],
                }
        return result

    def page(self, limit: int, before: str | None):
        try:
            states = self._file("states")
        except FileNotFoundError:
            keys = []
        else:
            keys = sorted(
                (
                    p.stem
                    for p in states.glob("*.json")
                    if re.fullmatch(BURST_ID, p.stem) and (before is None or p.stem < before)
                ),
                reverse=True,
            )
        return {
            "items": [self._entry(key, detail=False) for key in keys[:limit]],
            "next_before": keys[limit - 1] if len(keys) > limit else None,
            "schedule": self.schedule(),
        }

    def detail(self, burst: str):
        return self._entry(burst, detail=True)

    def artifact(self, burst: str, name: str):
        if not re.fullmatch(ARTIFACT_NAME, name):
            raise FileNotFoundError(name)
        report = self.detail(burst)["report"]
        item = next((a for a in (report or {}).get("artifacts", []) if a["name"] == name), None)
        if item is None:
            raise FileNotFoundError(name)
        data = self._file("reports", burst, name).read_bytes()
        if len(data) != item["byte_count"] or hashlib.sha256(data).hexdigest() != item["sha256"]:
            raise ValueError("published artifact does not match receipt")
        return data

    def recording_file(self, burst: str, name: str):
        if not re.fullmatch(BURST_ID, burst):
            raise FileNotFoundError(burst)
        state = self._json("states", burst + ".json")
        if not state or state["status"] != "verified":
            raise FileNotFoundError(burst)
        receipt = self._json("recordings", burst, "verified.json")
        if not receipt or receipt["source_capture_sha256"] != state["capture_manifest_sha256"]:
            raise ValueError("recording receipt identity mismatch")
        if name == "verified.json":
            return self._file("recordings", burst, name).read_bytes()
        if name == "capture.json":
            expected = receipt["source_capture_sha256"]
        elif re.fullmatch(r"frame-[0-9]{4}\.ci16", name):
            index = int(name[6:10])
            if index < len(receipt["iq_sha256"]):
                expected = receipt["iq_sha256"][index]
            elif name == receipt["witness"]["iq_file"]:
                expected = receipt["witness"]["iq_sha256"]
            else:
                raise FileNotFoundError(name)
        else:
            raise FileNotFoundError(name)
        data = self._file("recordings", burst, name).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("recorded file does not match verification receipt")
        return data
