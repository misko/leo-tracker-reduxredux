"""Read the minute recorder's published state, verified IQ and atomic analysis bundles."""

import functools
import hashlib
import json
import re
import time
from pathlib import Path

from leo.contracts.rooftop_donor import repeated_pair, score
from leo.contracts.rooftop_ground_tracks import is_map_file
from leo.contracts.starlink_frequency import channel_from_id_if, second_xyz_tuning
from leo.storage import (
    minute_decision_audit,
    minute_ground_tracks,
    minute_layout_ids,
    minute_los,
    minute_offsets,
    minute_profiles,
)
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
    "recovery",
    "fullsamp",
)


def _verified_channel(actual_if_hz):
    if type(actual_if_hz) is int:
        try:
            return channel_from_id_if(actual_if_hz)
        except ValueError:
            pass
    return None


def _witness_file(receipt):
    kind = receipt.get("schema")
    if kind in minute_profiles.REFILLS:
        # Native profiles store the witness as the refill immediately after science.
        count = receipt["frames"]
        if (
            count != len(receipt["iq_sha256"])
            or count != minute_profiles.REFILLS[kind]
            or receipt["witness"]["first_sample_sequence"] != receipt["end_sample_sequence"]
        ):
            raise ValueError("Profile witness does not follow its verified science interval")
        return f"frame-{count:04d}.ci16"
    return receipt["witness"]["iq_file"]


def _clock_identity(clock, report, published):
    """Reconcile independent reads of one strict clock, including full/partial conflicts."""
    reads = [
        dict(
            status=clock.get("id_decision"),
            low16=clock.get("confirmed_id"),
            low15=clock.get("low15"),
        )
    ]
    if published:
        reads.append(published["identity"])
    recovery = next(
        (
            c
            for c in (report.get("recovery") or {}).get("clocks", ())
            if c["clock"] == clock["clock"] and c.get("origin") == "strict"
        ),
        {},
    )
    conflict = recovery.get("conflicting_ids") or any(
        r.get("status") == "conflicting_reads" for r in reads
    )
    full = {
        r["low16"] for r in reads if r.get("status") == "accepted" and r.get("low16") is not None
    }
    partial = {
        r["low15"]
        for r in reads
        if r.get("status") in ("accepted", "low15_only") and r.get("low15") is not None
    }
    # The recovery ledger reconciles original and expanded independent reads.
    # Donor-guided decisions live outside this sealed per-clock ledger.
    if recovery.get("pooled_id") is not None:
        full.add(recovery["pooled_id"])
    partial.update(word & 0x7FFF for word in full)
    if conflict or len(full) > 1 or len(partial) > 1:
        return dict(status="conflicting_reads", low16=None, low15=None)
    return dict(
        status="accepted" if full else "low15_only" if partial else "abstain",
        low16=next(iter(full), None),
        low15=next(iter(partial), None),
    )


def _orbit_match(target, donor, word):
    rows = [(p or {}).get("orbit_by_word", {}).get(str(word), {}) for p in (target, donor)]
    if any(row.get("status") in ("ambiguous", "not_visible") for row in rows):
        return False
    if any(
        row.get("status") != "unique_visible"
        or not row.get("norad")
        or not row.get("catalog_sha256")
        for row in rows
    ):
        return None
    return rows[0]["norad"] == rows[1]["norad"]


def _clock_product(product, number):
    return next(
        (
            c
            for c in (product or {}).get("clocks", ())
            if c["clock"] == number and c.get("origin") == "strict"
        ),
        None,
    )


def _other_clock_reads(report, product, selected):
    reads = [
        _clock_identity(c, report, _clock_product(product, c["clock"]))
        for c in report.get("clocks", ())
        if c["clock"] != selected
    ]
    for clock in (report.get("recovery") or {}).get("clocks", ()):
        if clock["clock"] != selected and clock.get("origin") in ("strict", "folded"):
            reads.append(
                dict(
                    status="conflicting_reads" if clock.get("conflicting_ids") else "accepted",
                    low16=clock.get("pooled_id"),
                )
            )
    return reads


def _blind_peer_clock(report, product):
    """Select a strict clock by clean frame count before reading its soft ID evidence."""
    if not report or not product or report.get("confirmed_ids") or not report.get("clocks"):
        return None
    if any(
        c.get("pooled_id") is not None or c.get("conflicting_ids")
        for c in (report.get("recovery") or {}).get("clocks", ())
    ):
        return None
    selected = min(report["clocks"], key=lambda c: (-c["eligible_frames"], c["clock"]))
    partials = {}
    for clock in report["clocks"]:
        n = clock["clock"]
        side = _clock_product(product, n)
        if not side:
            return None
        raw = (clock.get("id_decision"), clock.get("confirmed_id"), clock.get("low15"))
        seen = side.get("identity") or {}
        reported = (seen.get("status"), seen.get("low16"), seen.get("low15"))
        for status, full, partial in (raw, reported):
            if status not in ("abstain", "low15_only") or full is not None:
                return None
            if status == "abstain" and partial is not None:
                return None
            if status == "low15_only" and (type(partial) is not int or not 0 <= partial < 32768):
                return None
        identity = _clock_identity(clock, report, side)
        if identity["status"] == "conflicting_reads":
            return None
        partials[n] = identity["low15"]
    n = selected["clock"]
    return (
        _clock_product(product, n)["evidence"],
        partials[n],
        {w for i, w in partials.items() if i != n and w is not None},
    )


def _repeated_pairs(summary, product, peers, donors):
    first = _blind_peer_clock(summary, product)
    pairs = []
    if first is None:
        return pairs
    for peer, peer_summary, peer_product in peers:
        second = _blind_peer_clock(peer_summary, peer_product)
        if second is None:
            continue
        item = repeated_pair(first[0], second[0])
        if not item:
            continue
        word = item["word"]
        low15 = word & 32767
        if any(
            partial not in (None, low15) or low15 in others
            for _, partial, others in (first, second)
        ):
            continue
        orbit = _orbit_match(product, peer_product, word)
        norad = product["orbit_by_word"][str(word)]["norad"] if orbit is True else None
        third_ids = sorted({r["low16"] for r in donors if r["burst"] != peer["burst"]})
        if item["control_veto"]:
            status, reason = "control_veto", "same_word_at_wrong_placement"
        elif orbit is False:
            status, reason = "orbit_conflict", "causal_identity_not_uniquely_matched"
        elif any(w != word for w in third_ids):
            status, reason = "cohort_conflict", "different_independent_id_in_third_window"
        elif orbit is True:
            status, reason = (
                "orbit_corroborated_pair",
                "four_random_halves_agree_unique_visible_object",
            )
        else:
            status, reason = "rf_only_pair", "causal_identity_receipt_unavailable"
        pairs.append(
            dict(
                **item,
                status=status,
                reason=reason,
                orbit_match=orbit,
                norad=norad,
                third_window_ids=third_ids,
            )
        )
    return pairs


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
        schedule = {
            **control,
            "active": control["enabled"] and (expiry is None or time.time_ns() < expiry),
        }
        check = self._json("pacing.json")
        if check and check.get("schema") == "leo.rooftop-analysis-pacing/v1":
            schedule["last_analysis_pacing_check"] = check
        return schedule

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

    def _entry(self, burst: str, *, detail: bool, offset_detail: bool = False):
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
            try:
                report_bytes = self._file("reports", burst, "summary.json").read_bytes()
            except FileNotFoundError:
                report_bytes = None
            if report_bytes is not None:
                report = json.loads(report_bytes)
            if report is None:
                work = self._json("work", burst + ".json")
                status = work["status"] if work else "pending_analysis"
            else:
                if report["source"]["manifest_sha256"] != state["capture_manifest_sha256"]:
                    raise ValueError("published report and verified capture differ")
                status = report["status"]
        actual_if_hz = (receipt or {}).get("actual_if_hz")
        verified_channel = _verified_channel(actual_if_hz)
        tuning = None
        if receipt and receipt.get("schema") == minute_profiles.SECOND_RECEIPT:
            requested = receipt["requested_if_hz"]
            tuning = second_xyz_tuning(requested, receipt["rf_bandwidth_hz"])
            if type(actual_if_hz) is not int or abs(actual_if_hz - requested) > 4:
                raise ValueError("Verified one-second IF differs from its requested center")
            verified_channel = 2
        recovery_clocks = ((report or {}).get("recovery") or {}).get("clocks", ())
        pending = [clock for clock in recovery_clocks if "joint_id" in clock]
        fullsamp = (report or {}).get("fullsamp")
        if pending or fullsamp is not None:
            source = report["source"]
            manifest = state["capture_manifest_sha256"]
            info = dict(
                burst=burst, channel=_verified_channel(actual_if_hz), manifest_sha256=manifest
            )
            sha = self._json("reports", burst, "sha256.json") or {}
            valid = (
                receipt
                and receipt.get("verified") is True
                and info["channel"] is not None
                and sha.get("summary.json") == hashlib.sha256(report_bytes).hexdigest()
                and source.get("iq_sha256") == receipt.get("iq_sha256")
                and source.get("center_hz") == actual_if_hz
            )
            strict = {c["clock"] for c in report.get("clocks", ())}
            for clock in pending:
                endpoint = (
                    valid
                    and clock.get("origin") == "strict"
                    and clock.get("clock") in strict
                    and minute_layout_ids.read_endpoint(self._file, info, report, clock, None, ())
                )
                if not endpoint or endpoint["method"] != "full-word-layout-id-v1":
                    clock.pop("joint_id")
                    clock.pop("joint_id_attempt", None)
            if fullsamp is not None:
                if not valid:
                    raise ValueError("FULLSAMP summary differs from the verified recording")
                self._verify_fullsamp(report, info, fullsamp, sha)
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
            "planned_rf_bandwidth_hz": state.get("planned_rf_bandwidth_hz"),
            "planned_tuning": state.get("planned_tuning"),
            "tuning": tuning,
            "channel": verified_channel,
            "actual_if_hz": actual_if_hz,
            "rf_bandwidth_hz": (receipt or {}).get("rf_bandwidth_hz"),
            "planned_gain_mode": state.get("planned_gain_mode"),
            "planned_manual_gain_db": state.get("planned_manual_gain_db"),
            "gain_mode": (receipt or {}).get("gain_mode"),
            "manual_gain_db": receipt.get("hardware_gain_db")
            if receipt and receipt.get("schema") == minute_profiles.SECOND_RECEIPT
            else (receipt or {}).get("manual_gain_db"),
            "previous_gap_samples": state.get("previous_gap_samples"),
            "previous_gap_host_bracket_ns": state.get("previous_gap_host_bracket_ns"),
            "message": (work or {}).get("error")
            or (report or {}).get("reason")
            or state.get("detail"),
            **{key: report[key] for key in _SUMMARY_KEYS if report and key in report},
        }
        is_profile = report and report.get("schema") in minute_profiles.SCHEMAS
        if is_profile:
            if not receipt:
                raise ValueError("Profile comparison lacks a verified capture")
            seal = self._json("reports", burst, "sha256.json") or {}
            result.update(
                minute_profiles.project(
                    report,
                    report_bytes,
                    receipt,
                    self._file("recordings", burst, "verified.json").read_bytes(),
                    seal,
                    detail=detail,
                )
            )
            if detail and report["schema"] in minute_profiles.WITH_FS05_PRODUCTS:
                self._add_ground_tracks(burst, result, seal)
                self._add_los(burst, result, seal, state["capture_manifest_sha256"])
            if offset_detail and report["schema"] in minute_profiles.WITH_FS05_PRODUCTS:
                clocks = report["views"]["full"]["clocks"]

                def read(filename):
                    return self._file("reports", burst, "full", filename).read_bytes()

                result["xyz_byte_offsets"] = minute_offsets.sealed_projection(
                    burst, clocks, seal, read
                )
                if "full/" + minute_decision_audit.FILENAME in seal:
                    result["xyz_decision_audit"] = minute_decision_audit.sealed_projection(
                        burst, clocks, seal, read
                    )
        elif report:
            result["quality"] = self._quality(burst, report, detail)
        if detail:
            result["capture_state"] = state
            if not is_profile:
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
                    "witness_file": _witness_file(receipt),
                }
        return result

    def _verify_fullsamp(self, report, info, fullsamp, seal):
        """Bind the public selection to its sealed primary product and checked ID evidence."""
        index = minute_layout_ids.read_ledger(self._file, info, report, "fullsamp.json", seal)
        if (
            index.get("schema") != "leo.rooftop-fullsamp/v1"
            or index.get("manifest_sha256") != info["manifest_sha256"]
            or any(index.get(k) != v for k, v in fullsamp.items())
        ):
            raise ValueError("Primary FULLSAMP index differs from the summary")
        diagnostics = {c["clock"]: c for c in (report.get("recovery") or {}).get("clocks", ())}
        words = set()
        for c in fullsamp["clocks"]:
            ident = c["identity"]
            word = ident["id_word"]
            if word is None:
                continue
            words.add(word)
            if ident["status"] not in ("supplemental_full", "layout_full"):
                continue
            n = c["clock"]
            distinct = ident["distinct_aperture"]
            sources = diagnostics.get(n, {})
            if distinct:
                prefix = f"clock-{n:02d}-fullsamp-"
                sources = {"clock": n}
                for name in ("layout", "joint"):
                    artifact = ident[name + "_artifact"]
                    if artifact is None:
                        continue
                    if artifact != prefix + name + "-id.json":
                        raise ValueError("Invalid FULLSAMP ID artifact")
                    ledger = minute_layout_ids.read_ledger(self._file, info, report, artifact, seal)
                    sources[name + "_id"] = ledger["summary"]
            if not distinct and ident["status"] == "supplemental_full":
                # The diagnostic joint ledger was already validated in _entry.
                joint = sources.get("joint_id") or {}
                ok = joint.get("artifact") == ident["joint_artifact"] and joint.get("word") == word
            else:
                endpoint = sources and minute_layout_ids.read_endpoint(
                    self._file, info, report, sources, None, (), strict_primary=distinct
                )
                ok = endpoint and not endpoint["control_veto"] and endpoint["word"] == word
            if not ok:
                raise ValueError("Primary FULLSAMP ID failed its evidence checks")
        if sorted(words) != fullsamp["confirmed_ids"]:
            raise ValueError("FULLSAMP spacecraft IDs differ from the clock decisions")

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

    def _triplet_window(self, cycle, index, channel):
        burst = f"{cycle}-{index:02d}"
        info = dict(burst=burst, channel=None, manifest_sha256=None, status="unpublished")
        state = self._json("states", burst + ".json")
        if not state:
            return info, None, None
        if (state.get("id"), state.get("cycle_id"), state.get("window_index")) != (
            burst,
            cycle,
            index,
        ):
            return dict(info, status="triplet_mismatch"), None, None
        if state["status"] != "verified":
            return dict(info, status=state["status"]), None, None
        manifest = state.get("capture_manifest_sha256")
        receipt = self._json("recordings", burst, "verified.json") or {}
        if (
            not manifest
            or receipt.get("source_capture_sha256") != manifest
            or receipt.get("verified") is not True
        ):
            return dict(info, status="unverified_source"), None, None
        actual = _verified_channel(receipt.get("actual_if_hz"))
        info.update(channel=actual, manifest_sha256=manifest)
        if actual is None or actual != channel:
            return (
                dict(info, status="different_channel" if actual else "unknown_channel"),
                None,
                None,
            )
        try:
            payload = self._file("reports", burst, "summary.json").read_bytes()
        except FileNotFoundError:
            return dict(info, status="pending_analysis"), None, None
        seal = self._json("reports", burst, "sha256.json") or {}
        if seal.get("summary.json") != hashlib.sha256(payload).hexdigest():
            return dict(info, status="invalid_report_seal"), None, None
        report = json.loads(payload)
        source = report["source"]
        if (
            source.get("manifest_sha256") != manifest
            or source.get("center_hz") != receipt.get("actual_if_hz")
            or source.get("iq_sha256") != receipt.get("iq_sha256")
        ):
            return dict(info, status="source_mismatch"), None, None
        name = "donor-evidence.json"
        asset = next((r for r in report.get("artifacts", ()) if r["name"] == name), None)
        if asset is None:
            extra = self._json("reports", ".donor-id-v1", burst + ".json")
            if extra is None:
                return dict(info, status="legacy_evidence_unavailable"), report, None
            product = extra.get("evidence")
            canonical = json.dumps(
                product, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode("utf-8")
            if (
                extra.get("schema") != "leo.rooftop-donor-supplement/v1"
                or extra.get("summary_sha256") != seal["summary.json"]
                or extra.get("evidence_sha256") != hashlib.sha256(canonical).hexdigest()
                or not isinstance(product, dict)
            ):
                return dict(info, status="invalid_supplement"), None, None
            info.update(evidence_origin="supplement", evidence_sha256=extra["evidence_sha256"])
        else:
            try:
                raw = self._file("reports", burst, name).read_bytes()
            except FileNotFoundError:
                return dict(info, status="invalid_evidence"), None, None
            if (
                len(raw) != asset["byte_count"]
                or hashlib.sha256(raw).hexdigest() != asset["sha256"]
                or asset["sha256"] != seal.get(name)
            ):
                return dict(info, status="invalid_evidence"), None, None
            product = json.loads(raw)
            info.update(evidence_origin="sealed", evidence_sha256=asset["sha256"])
        if (product.get("schema"), product.get("manifest_sha256"), product.get("channel")) != (
            "leo.rooftop-donor-evidence/v1",
            manifest,
            channel,
        ):
            return dict(info, status="source_mismatch"), None, None
        indices = set()
        strict = {c["clock"] for c in report.get("clocks", ())}
        for row in product.get("clocks", ()):
            n = row.get("clock")
            e = row.get("evidence") or {}
            if (
                n not in strict
                or n in indices
                or row.get("origin") != "strict"
                or (
                    e.get("burst"),
                    e.get("clock"),
                    e.get("channel"),
                    e.get("manifest_sha256"),
                    e.get("iq_sha256"),
                )
                != (burst, n, channel, manifest, source.get("iq_sha256"))
            ):
                return dict(info, status="clock_source_mismatch"), None, None
            indices.add(n)
        return dict(info, status="published"), report, product

    def _layout_candidates(self, info, report, product):
        results = []
        if not report:
            return results
        original = {c["clock"]: c for c in report.get("clocks", ())}
        for clock in (report.get("recovery") or {}).get("clocks", ()):
            n = clock["clock"]
            if clock.get("origin") != "strict" or n not in original or not clock.get("layout_id"):
                continue
            identity = _clock_identity(original[n], report, _clock_product(product, n))
            others = _other_clock_reads(report, product, n)
            entry = minute_layout_ids.read_endpoint(
                self._file, info, report, clock, identity, others
            )
            if entry:
                results.append(entry)
        return results

    def _donor_context(self, item):
        cycle, index, channel = item["cycle_id"], item["window_index"], item["channel"]
        out = dict(
            schema="leo.rooftop-donor-context/v1",
            status="not_applicable",
            reason="no_verified_triplet_channel",
            cycle_id=cycle,
            channel=channel,
            target_clock=None,
            target_manifest_sha256=item["capture_state"].get("capture_manifest_sha256"),
            guided_id=None,
            donors=[],
            peers=[],
            decisions=[],
        )
        if (
            type(index) is not int
            or index not in (1, 2, 3)
            or not channel
            or f"{cycle}-{index:02d}" != item["id"]
        ):
            return out
        target, target_report, target_product = self._triplet_window(cycle, index, channel)
        out["target_evidence_origin"] = target.get("evidence_origin")
        out["target_evidence_sha256"] = target.get("evidence_sha256")
        sources = []
        peer_windows = []
        for peer_index in (1, 2, 3):
            if peer_index == index:
                continue
            peer, report, product = self._triplet_window(cycle, peer_index, channel)
            peer_windows.append((peer, report, product))
            out["peers"].append(peer)
            for clock in (report or {}).get("clocks", ()):
                number = clock["clock"]
                side = _clock_product(product, number)
                identity = _clock_identity(clock, report, side)
                if identity["status"] == "conflicting_reads":
                    peer.setdefault("conflicting_clocks", []).append(number)
                if (
                    identity["status"] != "accepted"
                    or clock.get("id_decision") != "accepted"
                    or clock.get("confirmed_id") != identity["low16"]
                    or (side and side["identity"].get("status") != "accepted")
                ):
                    continue
                donor = dict(
                    burst=peer["burst"],
                    clock=number,
                    channel=channel,
                    other_clock_ids=_other_clock_reads(report, product, number),
                    manifest_sha256=peer["manifest_sha256"],
                    iq_sha256=report["source"].get("iq_sha256"),
                    **identity,
                )
                out["donors"].append(
                    {k: donor[k] for k in ("burst", "clock", "low16", "manifest_sha256")}
                )
                sources.append((donor, product))
        pairs = _repeated_pairs(target_report, target_product, peer_windows, out["donors"])
        if pairs:
            out["repeated_pairs"] = pairs
        local = self._layout_candidates(target, target_report, target_product)
        if local:
            layout_pairs = []
            for peer, report, product in peer_windows:
                endpoints = self._layout_candidates(peer, report, product)
                third = {r["low16"] for r in out["donors"] if r["burst"] != peer["burst"]}
                for a in local:
                    for b in endpoints:
                        ambiguous = any(
                            sum(other["word"] == a["word"] for other in group) > 1
                            for group in (local, endpoints)
                        )
                        comparison = minute_layout_ids.pair(a, b, third, ambiguous)
                        if comparison:
                            layout_pairs.append(comparison)
            if layout_pairs:
                out["layout_id_pairs"] = layout_pairs
        if not sources:
            return dict(out, reason="no_independent_same_channel_donor")
        if len({donor["low16"] for donor, _ in sources}) != 1:
            return dict(out, status="conflict", reason="independent_donors_disagree")
        if not target_report:
            return dict(out, status="unavailable", reason=target["status"])
        clocks = target_report.get("clocks", [])
        if not clocks:
            return dict(out, status="not_applicable", reason="no_strict_target_clock")
        # Freeze the target without consulting ID evidence or comparing candidate scores.
        chosen = min(clocks, key=lambda c: (-c["eligible_frames"], c["clock"]))
        n = chosen["clock"]
        out["target_clock"] = n
        match = _clock_product(target_product, n)
        held_id = _clock_identity(chosen, target_report, match)
        word = sources[0][0]["low16"]
        others = _other_clock_reads(target_report, target_product, n)
        if (
            held_id["status"] == "conflicting_reads"
            or any(r.get("low16") == word for r in others)
            or (held_id["low16"] is not None and held_id["low16"] != word)
            or (held_id["low15"] is not None and held_id["low15"] != (word & 0x7FFF))
        ):
            return dict(out, status="conflict", reason="target_identity_conflict")
        if not match:
            return dict(out, status="unavailable", reason="target_clock_evidence_unavailable")
        for donor, product in sources:
            orbit = _orbit_match(target_product, product, word)
            outcome = score(
                match["evidence"], donor, held_id=held_id, other_clock_ids=others, orbit_match=orbit
            )
            out["decisions"].append({**outcome, "donor_burst": donor["burst"], "word": word})
        decisions = out["decisions"]
        status = next(
            (
                key
                for key in (
                    "conflict",
                    "confirmed_donor_guided",
                    "rf_supported",
                    "failed",
                    "insufficient",
                    "not_applicable",
                )
                if any(d["status"] == key for d in decisions)
            ),
            decisions[0]["status"],
        )
        reason = next(d["reason"] for d in decisions if d["status"] == status)
        if status != "conflict" and held_id["status"] == "accepted":
            return dict(
                out, status="independently_confirmed", reason="target_has_independent_full_id"
            )
        return dict(
            out,
            status=status,
            reason=reason,
            guided_id=word if status == "confirmed_donor_guided" else None,
        )

    def _add_ground_tracks(self, burst, result, seal):
        assets = {a["name"]: a for a in result["report"]["artifacts"]}
        clocks = result["profile"]["views"]["full"]["clocks"]
        links = result["report"]["artifacts"]
        native = [a for a in links if is_map_file(a["path"])]
        extra = {}
        try:
            if minute_ground_tracks.MANIFEST not in seal:
                if native:
                    raise ValueError("Native map files lack a ground-track manifest")
                supplement = self._json(
                    "reports", minute_ground_tracks.DIRECTORY, burst, "bundle.json"
                )
                if supplement is None:
                    return
                extra = minute_ground_tracks.supplemental_assets(burst, clocks, seal, supplement)
                if assets.keys() & extra.keys():
                    raise ValueError("Ground-track supplement overlaps sealed files")
                assets.update(extra)
            result["ground_tracks"] = minute_ground_tracks.projection(
                burst, clocks, assets, lambda a: self._profile_artifact(burst, a).read_bytes()
            )
            links.extend(extra.values())
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
            if native:
                result["report"]["artifacts"] = [a for a in links if a not in native]
            result["ground_tracks"] = {"status": "unavailable", "clocks": []}

    def _los_assets(self, burst, seal):
        bundle = self._json("reports", minute_los.contract.DIRECTORY, burst, "bundle.json")
        return minute_los.assets(burst, seal, bundle)

    def _add_los(self, burst, result, seal, manifest):
        links = result["report"]["artifacts"]
        links[:] = [a for a in links if a["path"] not in minute_los.FILES]
        try:
            assets = self._los_assets(burst, seal)
            if not assets:
                return
            result["los_metrics"] = minute_los.projection(
                lambda a: self._profile_artifact(burst, a),
                burst,
                assets,
                result["profile"]["views"]["full"]["clocks"],
                manifest,
            )
        except (OSError, ValueError, KeyError, TypeError):
            result["los_metrics"] = {"status": "unavailable", "clocks": []}
            return
        links.extend(assets.values())

    def _profile_artifact(self, burst, asset):
        location = ["reports"]
        if asset.get("supplement") == minute_ground_tracks.DIRECTORY:
            location.append(minute_ground_tracks.DIRECTORY)
        elif asset.get("supplement") == minute_los.contract.DIRECTORY:
            location.append(minute_los.contract.DIRECTORY)
        return self._file(*location, burst, *asset["path"].split("/"))

    def detail(self, burst: str):
        item = self._entry(burst, detail=True, offset_detail=True)
        if "profile" in item:
            item["z_bit_masks"] = minute_profiles.z_bit_masks(
                item,
                lambda view, filename: self._file("reports", burst, view, filename).read_bytes(),
            )
        else:
            item["donor_context"] = self._donor_context(item)
        return item

    def artifact(self, burst: str, name: str):
        if not re.fullmatch(ARTIFACT_NAME, name):
            raise FileNotFoundError(name)
        report = self._entry(burst, detail=True)["report"]
        item = next((a for a in (report or {}).get("artifacts", []) if a["name"] == name), None)
        if item is None:
            raise FileNotFoundError(name)
        path = (
            self._profile_artifact(burst, item)
            if report.get("schema") in minute_profiles.SCHEMAS
            else self._file("reports", burst, name)
        )
        data = path.read_bytes()
        if ("byte_count" in item and len(data) != item["byte_count"]) or hashlib.sha256(
            data
        ).hexdigest() != item["sha256"]:
            raise ValueError("published artifact does not match receipt")
        return data

    def los_trend_csv(self, bursts: list[str]) -> bytes:
        def files():
            for burst in dict.fromkeys(bursts):
                if not re.fullmatch(BURST_ID, burst):
                    raise FileNotFoundError(burst)
                seal = self._json("reports", burst, "sha256.json")
                if not seal:
                    continue
                assets = self._los_assets(burst, seal)
                if not assets:
                    continue
                item = self._entry(burst, detail=False)
                if (item.get("profile") or {}).get("algorithm_name") not in (
                    "FULLSAMP05",
                    "FULLSAMP06",
                    "FULLSAMP07",
                ):
                    raise ValueError("LOS trend record lacks a verified line-of-sight profile")
                yield (
                    burst,
                    self._json("states", burst + ".json")["capture_manifest_sha256"],
                    item["profile"]["views"]["full"]["clocks"],
                    minute_los.verified(
                        functools.partial(self._profile_artifact, burst),
                        assets,
                        minute_los.CSV_PATH,
                    ),
                )

        return minute_los.export(files())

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
            elif name == _witness_file(receipt):
                expected = receipt["witness"]["iq_sha256"]
            else:
                raise FileNotFoundError(name)
        else:
            raise FileNotFoundError(name)
        data = self._file("recordings", burst, name).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("recorded file does not match verification receipt")
        return data
