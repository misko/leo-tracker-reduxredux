"""Score a sealed, donor-independent ID evidence table against one external gated word."""

import math
import re

SCHEMA = "leo.rooftop-donor-clock/v1"
PLACEMENTS = ("target", "following_symbol", "displaced_342us", "displaced_620us")
_WINDOW = re.compile(r"(\d{8}T\d{6}Z)-0[123]")
_DIGEST = re.compile(r"[0-9a-f]{64}")


def _parts(evidence):
    if evidence.get("schema") != SCHEMA or tuple(evidence.get("placements", ())) != PLACEMENTS:
        raise ValueError("unrecognized rooftop donor evidence schema or placement order")
    counts, cells = evidence["half_counts"], evidence["half_signs"]
    if len(counts) != 2 or len(cells) != 2 or any(type(n) is not int or n < 0 for n in counts):
        raise ValueError("expected two random whole-frame halves")
    for count, half in zip(counts, cells, strict=True):
        if len(half) != 4 or any(len(arm) != 16 for arm in half):
            raise ValueError("expected four placements with sixteen LSB-first means")
        for arm in half:
            if count == 0:
                if any(v is not None for v in arm):
                    raise ValueError("an empty half has no measured means")
            elif any(
                type(v) not in (float, int) or not math.isfinite(v) or abs(v) > 1.000001
                for v in arm
            ):
                raise ValueError("invalid measured phase cosine")
    return counts, cells


def _nominate(a, b):
    if any(x == 0 or y == 0 or (x < 0) != (y < 0) for x, y in zip(a, b, strict=True)):
        return None
    return sum((v < 0) << bit for bit, v in enumerate(a))


def target_word(evidence):
    """Return the only word that could pass the target half test, for causal lookup only."""
    counts, cells = _parts(evidence)
    return _nominate(cells[0][0], cells[1][0]) if all(counts) else None


def _peer_observation(evidence):
    counts, cells = _parts(evidence)
    if not all(counts):
        return None
    nominations = {arm: _nominate(cells[0][i], cells[1][i]) for i, arm in enumerate(PLACEMENTS)}
    if nominations["target"] is None:
        return None
    return dict(
        burst=evidence["burst"],
        clock=evidence["clock"],
        manifest_sha256=evidence["manifest_sha256"],
        half_counts=list(counts),
        weakest_margin=min(abs(v) for half in cells for v in half[0]),
        placement_words=nominations,
    )


def repeated_pair(local, peer):
    """Symmetric RF nomination from two distinct physical windows, with three matched controls."""
    a, b = (_WINDOW.fullmatch(e.get("burst") or "") for e in (local, peer))
    if not a or not b or a[1] != b[1] or a[0] == b[0]:
        return None
    channel = local.get("channel")
    if (
        type(channel) is not int
        or not 1 <= channel <= 8
        or type(peer.get("channel")) is not int
        or peer["channel"] != channel
    ):
        return None
    ma, mb = (e.get("manifest_sha256") for e in (local, peer))
    if any(not isinstance(m, str) or not _DIGEST.fullmatch(m) for m in (ma, mb)) or ma == mb:
        return None
    try:
        ia, ib = (_digests(e.get("iq_sha256")) for e in (local, peer))
        if not ia or not ib or not ia.isdisjoint(ib):
            return None
        left, right = (_peer_observation(e) for e in (local, peer))
    except (KeyError, TypeError, ValueError):
        # Optional UI evidence must fail closed if one persisted table is malformed.
        return None
    if (
        not left
        or not right
        or left["placement_words"]["target"] != right["placement_words"]["target"]
    ):
        return None
    word = left["placement_words"]["target"]
    veto = any(p["placement_words"][arm] == word for p in (left, right) for arm in PLACEMENTS[1:])
    return dict(word=word, channel=channel, local=left, peer=right, control_veto=veto)


def _word(read):
    return read.get("low16", read.get("confirmed_id"))


def _status(read):
    return read.get("status", read.get("id_decision"))


def _disagrees(read, word):
    return (
        _status(read) == "conflicting_reads"
        or bool(read.get("conflicting"))
        or read.get("low15") not in (None, word & 0x7FFF)
        or _word(read) not in (None, word)
        or any(
            _disagrees(r, word) for r in (read.get("evidence") or read.get("reads") or {}).values()
        )
    )


def _other_could_be_same(read, word):
    if _word(read) is not None:
        return _word(read) == word
    if read.get("low15") == word & 0x7FFF:
        return True
    if _status(read) == "conflicting_reads" or read.get("conflicting"):
        candidates = read.get("evidence") or read.get("reads")
        return not candidates or any(_other_could_be_same(v, word) for v in candidates.values())
    return False


def _digests(values):
    if values is None or values == []:
        return None
    if (
        not isinstance(values, (list, tuple))
        or len(values) != 8
        or any(not isinstance(v, str) or not _DIGEST.fullmatch(v) for v in values)
    ):
        raise ValueError("expected eight science refill SHA-256 digests")
    return set(values)


def score(evidence, donor, *, held_id, other_clock_ids=(), orbit_match=None):
    """Compare one externally nominated, independently gated low16 to four RF placements.

    The caller resolves causal catalog visibility at both ends. True attests
    the same unique, exact, visible spacecraft, False a contradiction, and
    None an unavailable resolution. Only confirmed_donor_guided includes that check.
    """
    counts, cells = _parts(evidence)
    word = _word(donor)
    out = dict(
        donor=donor.get("burst"),
        donor_clock=donor.get("clock"),
        donor_word=word,
        donor_manifest_sha256=donor.get("manifest_sha256"),
        held=evidence["burst"],
        held_clock=evidence["clock"],
        held_manifest_sha256=evidence.get("manifest_sha256"),
        channel=evidence.get("channel"),
        rf_status="untested",
        placements=[],
        target_pass=None,
        control_passes=None,
        half_counts=list(counts),
        orbit_match=orbit_match,
    )

    def result(status, reason):
        return dict(**out, status=status, reason=reason)

    if orbit_match is not None and type(orbit_match) is not bool:
        raise ValueError("orbit_match must be True, False or None")
    if (
        _status(donor) != "accepted"
        or type(word) is not int
        or not 0 <= word < 65536
        or type(donor.get("clock")) is not int
        or donor["clock"] < 1
    ):
        return result("not_applicable", "donor_lacks_independently_gated_low16")
    if donor.get("low15") != word & 0x7FFF or _disagrees(donor, word):
        return result("conflict", "donor_reads_disagree")
    here, there = (_WINDOW.fullmatch(out[k] or "") for k in ("held", "donor"))
    if not here or not there or here[1] != there[1] or here[0] == there[0]:
        return result("not_applicable", "not_distinct_windows_of_one_triplet")
    if (
        type(donor.get("channel")) is not int
        or type(evidence.get("channel")) is not int
        or donor["channel"] != evidence["channel"]
        or not 1 <= donor["channel"] <= 8
    ):
        return result("not_applicable", "channels_differ_or_unknown")
    manifests = [out[k] for k in ("donor_manifest_sha256", "held_manifest_sha256")]
    if (
        any(not isinstance(m, str) or not _DIGEST.fullmatch(m) for m in manifests)
        or manifests[0] == manifests[1]
    ):
        return result("not_applicable", "no_distinct_verified_manifests")
    here_iq, there_iq = (_digests(x.get("iq_sha256")) for x in (evidence, donor))
    disjoint = here_iq.isdisjoint(there_iq) if here_iq and there_iq else None
    out["disjoint_iq"] = disjoint
    if disjoint is False:
        return result("not_applicable", "overlapping_iq_payloads")
    if not all(counts):
        out["rf_status"] = "insufficient"
        return result("insufficient", "empty_random_half")
    for arm, name in enumerate(PLACEMENTS):
        matched, margins = [], []
        for half in cells:
            aligned = [(-v if (word >> b) & 1 else v) for b, v in enumerate(half[arm])]
            matched.append(sum(v > 0 for v in aligned))
            margins.append(min(aligned))
        out["placements"].append(
            dict(
                placement=name,
                matching_bits=matched,
                weakest_bit_margin=min(margins),
                passed=matched == [16, 16],
            )
        )
    out["target_pass"] = out["placements"][0]["passed"]
    out["control_passes"] = sum(p["passed"] for p in out["placements"][1:])
    out["rf_status"] = (
        "control_matched"
        if out["control_passes"]
        else "target_failed"
        if not out["target_pass"]
        else "supported"
    )
    if _disagrees(held_id, word):
        return result("conflict", "held_clock_reads_disagree")
    if any(
        _other_could_be_same(r, word) for r in (*other_clock_ids, *donor.get("other_clock_ids", ()))
    ):
        return result("conflict", "another_clock_may_carry_the_same_id")
    if out["rf_status"] != "supported":
        return result("failed", out["rf_status"])
    if orbit_match is False:
        return result("conflict", "causal_identity_not_uniquely_matched")
    if orbit_match is None or disjoint is None:
        return result("rf_supported", "causal_or_iq_independence_receipt_unavailable")
    return result("confirmed_donor_guided", "target_replicates_controls_reject_identity_unique")
