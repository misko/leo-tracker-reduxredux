"""FULLSAMP02 arbitration of the narrow, variable-layout and supplemental RF ID evidence."""

from tools.rooftop_burst_replay import joint_id, layout_id, layout_publication, minute_fields


def mask_word(mask, ones):
    if not 0 <= mask <= 65535 or not 0 <= ones <= 65535 or ones & ~mask:
        raise ValueError("One bits must be a subset of the 16-bit evidence mask")
    return dict(
        id_bits=mask.bit_count(),
        id_mask=hex(mask),
        id_ones=hex(ones),
        id_word=ones if mask == 65535 else None,
    )


def combine(legacy, primary, supplement):
    """Conflict veto, then prefer a qualified whole word or the stronger partial mask."""
    old_mask, old_ones = int(legacy["id_mask"], 16), int(legacy["id_ones"], 16)
    if primary is None or primary["control_veto"]:
        return dict(legacy, status="legacy" if old_mask else "abstain", conflict=False)
    source = supplement or primary
    new_mask, new_ones = (int(source[x], 16) for x in ("tested_mask", "ones"))
    new = mask_word(new_mask, new_ones)
    if new["id_word"] != source["word"]:
        raise ValueError("Whole-word evidence mask and gated result disagree")
    if (old_ones ^ new_ones) & (old_mask & new_mask):
        return dict(**mask_word(0, 0), status="conflicting_rf_readers", conflict=True)
    if legacy["id_word"] is not None:
        return dict(legacy, status="legacy_full", conflict=False)
    if supplement:
        return dict(new, status="supplemental_full", conflict=False)
    if new_mask == 65535:
        return dict(new, status="layout_full", conflict=False)
    # The legacy reader admits a low-15 suffix as a unit. The layout reader admits
    # individual bits. A synthetic union of two partials did not pass a full gate.
    if old_mask and old_mask.bit_count() >= new_mask.bit_count():
        return dict(legacy, status="legacy_partial", conflict=False)
    return dict(new, status="layout_partial" if new_mask else "abstain", conflict=False)


def legacy_evidence(result):
    reconciled = minute_fields.reconcile_ids(result["reads"])
    if any(reconciled[key] != result[key] for key in reconciled):
        raise ValueError("The two original ID fits disagree with the stored decision")
    return narrow_mask(reconciled)


def narrow_mask(decision):
    full, low = decision["low16"], decision["low15"]
    if full is not None:
        return mask_word(65535, full)
    return mask_word(32767, low) if low is not None else mask_word(0, 0)


def decide(original, primary, supplement):
    """Return the canonical mask and word, including explicit conflicting-read abstentions."""
    legacy = legacy_evidence(original)
    if original["status"] == "conflicting_reads":
        return dict(**mask_word(0, 0), status="conflicting_legacy_fits", conflict=True)
    return combine(legacy, primary, supplement)


def strict_competitors(tracks, clock):
    """Use the competing accepted starts on the same strict roster as the FS01 replay."""
    return [event for event in layout_publication.accepted_events(tracks) if event[2] != clock]


def decision_for_worker(
    original_id,
    layout_summary,
    joint_summary,
    *,
    rows,
    strict_competitors,
    diagnostic_competitors,
    burst,
    number,
    staging,
    source,
    channel,
):
    """Arbitrate exactly the strict frame slots used by FS01 and retain their evidence ledgers."""
    strict_rows = layout_publication.clean_apertures(rows or [], strict_competitors)
    strict_slots = [int(r["slot"]) for r in strict_rows]
    diagnostic_slots = [
        int(r["slot"])
        for r in layout_publication.clean_apertures(rows or [], diagnostic_competitors)
    ]
    distinct = strict_slots != diagnostic_slots
    if distinct:
        # The catalog matches do not enter the RF ID decision.
        args = staging, strict_rows, source, burst, channel, number, ()
        options = dict(orbit_reader=lambda *_: {}, strict_primary=True)
        layout_summary = layout_id.publish(*args, **options)
        extra = joint_id.publish(*args, layout_summary, **options)
        joint_summary = extra.get("joint_id")
    if layout_summary is not None and len(strict_slots) != layout_summary["frames"]:
        raise ValueError("Strict frame slots disagree with the published ID layout ledger")
    return dict(
        **decide(original_id, layout_summary, joint_summary),
        method="fullsamp02-id-v1",
        narrow_artifact=f"clock-{number:02d}-id.json",
        layout_artifact=layout_summary["artifact"] if layout_summary else None,
        joint_artifact=joint_summary["artifact"] if joint_summary else None,
        strict_slots=strict_slots,
        distinct_aperture=distinct,
    )
