"""Read and compare independently sealed spacecraft ID candidates from rooftop bursts."""

import hashlib
import json
import math
import re

CONTROLS = ("following_symbol", "displaced_342us", "displaced_620us")
DIGEST = re.compile(r"[0-9a-f]{64}")


def digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def word(value):
    return type(value) is int and 0 <= value <= 65535


def read_ledger(read_file, info, report, name, seal):
    assets = [r for r in report.get("artifacts", ()) if r.get("name") == name]
    if len(assets) != 1:
        raise ValueError("Missing or duplicate report ledger")
    asset = assets[0]
    raw = read_file("reports", info["burst"], name).read_bytes()
    if not (
        hashlib.sha256(raw).hexdigest() == asset["sha256"] == seal.get(name)
        and len(raw) == asset["byte_count"]
    ):
        raise ValueError("Invalid report ledger receipt")
    return json.loads(raw)


def _number(x):
    return type(x) in (float, int) and math.isfinite(x)


def _row(x):
    return isinstance(x, list) and len(x) == 16 and all(_number(v) for v in x)


def _agreeing_signs(record):
    votes = record["half_signed_evidence"]
    if len(votes) != 6 or not all(_row(row) for row in votes):
        raise ValueError("Invalid ID half evidence")
    mask = ones = 0
    for i, values in enumerate(zip(*votes, strict=True)):
        if min(values) > 0 or max(values) < 0:
            mask |= 1 << i
            if max(values) < 0:
                ones |= 1 << i
    full = ones if mask == 65535 else None
    if (mask, ones, mask.bit_count(), full) != (
        record["mask"],
        record["ones"],
        record["bits"],
        record["word"],
    ):
        raise ValueError("ID votes and reported mask disagree")
    return mask, ones, full


def _joint_evidence(doc, previous, baseline):
    summary = doc["summary"]
    word_id = summary["word"]
    old_mask = int(previous["tested_mask"], 16)
    added = old_mask ^ 65535
    controls = previous["controls"]
    if not (
        previous["method"] == "opposite-parity-layout-id-v1"
        and previous["artifact"] == doc["previous_artifact"]
        and baseline["schema"] == "leo.rooftop-layout-id/v1"
        and baseline["summary"] == previous
        and previous["frames"] == summary["frames"]
        and previous["halves"] == 6
        and previous["word"] is None
        and previous["control_veto"] is False
        and set(controls) == set(CONTROLS)
        and all(v is None or word(v) for v in controls.values())
        and word_id not in controls.values()
        and word(old_mask)
        and added
        and int(summary["previous_mask"], 16) == old_mask
        and int(summary["added_mask"], 16) == added
        and previous["consistent_bits"] == old_mask.bit_count()
        and int(previous["ones"], 16) == (old_mask & word_id)
        and summary["control_veto"] is False
        and all(
            doc[k] == baseline[k]
            for k in (
                "burst",
                "clock",
                "channel",
                "manifest_sha256",
                "iq_sha256",
                "rf_center_hz",
                "sample_rate_hz",
                "half_slots",
            )
        )
    ):
        return False
    halves = doc["half_slots"]
    partitions = {frozenset((frozenset(halves[i]), frozenset(halves[i + 1]))) for i in (0, 2, 4)}
    arms = ("target", *CONTROLS)
    if len(partitions) != 3 or doc["direct_arms"] != list(arms):
        return False
    # The prior reader serializes votes to five decimals. Near-zero rounded
    # evidence cannot certify an earlier sign if the stored mask requires it.
    for ledger, name, expected_target, expected_controls in (
        (baseline, "layouts", (old_mask, old_mask & word_id, None), controls),
        (doc, "joint", (65535, word_id, word_id), summary["controls"]),
    ):
        records = [r for r in ledger["methods"] if r["method"] == name]
        if len(records) != len(arms) or {r["arm"] for r in records} != set(arms):
            return False
        for record in records:
            read = _agreeing_signs(record)
            if record["arm"] == "target":
                if read != expected_target:
                    return False
            elif read[2] != expected_controls[record["arm"]]:
                return False
    direct = doc["direct_evidence"]
    if len(direct) != 6:
        return False
    margins = []
    for half in direct:
        if len(half) != 4 or not all(_row(row) for row in half) or min(half[0]) <= 0:
            return False
        for i, (target, *other) in enumerate(zip(*half, strict=True)):
            if added & (1 << i):
                margins.append(target - max(0, *other))
    margin = min(margins)
    measured = summary["min_added_margin"]
    return (
        margin > 0
        and _number(measured)
        and measured > 0
        and math.isclose(margin, measured, rel_tol=1e-12)
    )


def read_endpoint(read_file, info, report, clock, identity, others, *, strict_primary=False):
    """Validate local seals, per-clock provenance, six random halves and the control policy."""
    n = clock["clock"]
    previous = clock.get("layout_id") or {}
    if not isinstance(previous, dict):
        return None
    joint = previous.get("consistent_bits") != 16
    summary = clock.get("joint_id") if joint else previous
    suffix = "joint-id" if joint else "layout-id"
    if (
        type(n) is not int
        or not isinstance(summary, dict)
        or summary.get("method")
        != ("full-word-layout-id-v1" if joint else "opposite-parity-layout-id-v1")
        or summary.get("consistent_bits") != 16
    ):
        return None
    prefix = f"clock-{n:02d}-{'fullsamp-' if strict_primary else ''}"
    name = prefix + suffix + ".json"
    source = report["source"]
    iq = source.get("iq_sha256")
    if not isinstance(iq, list) or len(iq) != 8 or not all(map(digest, iq)) or len(set(iq)) != 8:
        return None
    if summary.get("artifact") != name or not digest(source.get("manifest_sha256")):
        return None
    try:
        seal = json.loads(read_file("reports", info["burst"], "sha256.json").read_bytes())
        doc = read_ledger(read_file, info, report, name, seal)
        if (
            doc["schema"],
            doc["burst"],
            doc["clock"],
            doc["channel"],
            doc["manifest_sha256"],
            doc["iq_sha256"],
            doc["rf_center_hz"],
            doc["sample_rate_hz"],
            doc["summary"],
        ) != (
            f"leo.rooftop-{suffix}/v1",
            info["burst"],
            n,
            info["channel"],
            info["manifest_sha256"],
            iq,
            source["center_hz"],
            60_000_000,
            summary,
        ):
            return None
        if source.get("sample_rate_hz") != 60_000_000:
            return None
        halves = doc["half_slots"]
        count = summary["frames"]
        if (
            len(halves) != 6
            or summary["halves"] != 6
            or type(count) is not int
            or count < 16
            or any(
                not isinstance(h, list)
                or len(h) not in (count // 2, (count + 1) // 2)
                or any(type(s) is not int or s < 0 for s in h)
                for h in halves
            )
        ):
            return None
        epoch_sets = [set(halves[i] + halves[i + 1]) for i in (0, 2, 4)]
        if (
            len(epoch_sets[0]) != count
            or any(s != epoch_sets[0] for s in epoch_sets[1:])
            or any(len(halves[i]) + len(halves[i + 1]) != count for i in (0, 2, 4))
        ):
            return None
        controls = summary["controls"]
        if set(controls) != set(CONTROLS) or not all(
            v is None or word(v) for v in controls.values()
        ):
            return None
        mask = int(summary["tested_mask"], 16)
        candidate = int(summary["ones"], 16)
        if mask != 65535 or summary["consistent_bits"] != 16 or not word(candidate):
            return None
        veto = candidate in controls.values()
        if (
            summary["control_veto"] is not veto
            or (summary["word"] is not None and not word(summary["word"]))
            or summary["word"] != (None if veto else candidate)
            or (summary.get("orbit") is not None and not isinstance(summary["orbit"], dict))
        ):
            return None
        if joint:
            old_name = prefix + "layout-id.json"
            if previous.get("artifact") != old_name or not _joint_evidence(
                doc, previous, read_ledger(read_file, info, report, old_name, seal)
            ):
                return None
    except (KeyError, TypeError, ValueError, OSError, OverflowError):
        return None
    return dict(
        burst=info["burst"],
        channel=info["channel"],
        clock=n,
        word=candidate,
        manifest_sha256=info["manifest_sha256"],
        iq_sha256=iq,
        frames=count,
        half_sizes=[len(h) for h in halves],
        artifact=name,
        controls=controls,
        control_veto=veto,
        orbit=summary.get("orbit"),
        identity=identity,
        others=others,
        method=summary["method"],
    )


def _mismatch(endpoint, candidate):
    local = endpoint["identity"]
    if (
        local["status"] == "conflicting_reads"
        or local.get("low16") not in (None, candidate)
        or local.get("low15") not in (None, candidate & 32767)
    ):
        return True
    return any(
        r["status"] == "conflicting_reads"
        or r.get("low16") == candidate
        or (r.get("low16") is None and r.get("low15") == candidate & 32767)
        for r in endpoint["others"]
    )


def _orbit(a, b):
    receipts = [p.get("orbit") or {} for p in (a, b)]
    if any(r.get("status") in ("ambiguous", "not_visible") for r in receipts):
        return False
    for r in receipts:
        if (
            r.get("status") != "unique_visible"
            or not digest(r.get("catalog_sha256"))
            or not digest(r.get("station_sha256"))
            or type(r.get("norad")) is not int
            or r["norad"] <= 0
            or not all(
                type(r.get(k)) is int
                for k in ("collected_utc_ns", "before_arm_utc_ns", "after_close_utc_ns")
            )
            or not 0 < r["collected_utc_ns"] < r["before_arm_utc_ns"] < r["after_close_utc_ns"]
        ):
            return None
    return (receipts[0]["norad"], receipts[0]["station_sha256"]) == (
        receipts[1]["norad"],
        receipts[1]["station_sha256"],
    )


def pair(a, b, third_ids, ambiguous_clocks):
    candidate = a["word"]
    if (
        candidate != b["word"]
        or a["channel"] != b["channel"]
        or a["burst"] == b["burst"]
        or a["manifest_sha256"] == b["manifest_sha256"]
        or not set(a["iq_sha256"]).isdisjoint(b["iq_sha256"])
    ):
        return None
    orbit = _orbit(a, b)
    if a["control_veto"] or b["control_veto"]:
        status = "control_veto"
    elif ambiguous_clocks or any(_mismatch(p, candidate) for p in (a, b)):
        status = "clock_conflict"
    elif any(w != candidate for w in third_ids):
        status = "cohort_conflict"
    elif orbit is False:
        status = "orbit_conflict"
    elif orbit is True:
        status = "orbit_corroborated_pair"
    else:
        status = "rf_only_pair"

    def public(p):
        return {
            k: p[k]
            for k in (
                "burst",
                "clock",
                "frames",
                "half_sizes",
                "manifest_sha256",
                "controls",
                "artifact",
                "method",
            )
        }

    return dict(
        word=candidate,
        channel=a["channel"],
        local=public(a),
        peer=public(b),
        status=status,
        orbit_match=orbit,
        norad=a["orbit"]["norad"] if orbit else None,
        third_window_ids=sorted(third_ids),
    )
