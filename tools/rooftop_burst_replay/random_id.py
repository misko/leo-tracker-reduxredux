"""Run the two-group rooftop ID gates on reproducibly shuffled physical frames."""

import hashlib

import numpy as np

METHOD = "random-frame-pooled-id-v1"


def evaluate(narrow, starts, cfos, slot_ids, burst_key, clock_number):
    """Apply one random partition to the signal, all controls, and the sixteenth bit."""
    from tools.rooftop_burst_replay.payload import wide

    # isort: split
    # payload loads the archived decoder and its reference files.
    from id_anchor import frame_report

    t = np.asarray(starts, dtype=float) * wide.mr.RATE / wide.SOURCE_RATE
    cfos, slots = np.asarray(cfos, dtype=float), np.asarray(slot_ids)
    if (
        t.ndim != 1
        or cfos.shape != t.shape
        or slots.shape != t.shape
        or (len(slots) and (not np.issubdtype(slots.dtype, np.integer) or (slots < 0).any()))
        or len(np.unique(slots)) != len(slots)
        or not np.isfinite(t).all()
        or not np.isfinite(cfos).all()
    ):
        raise ValueError("Expected aligned ID starts, carriers and unique physical frame slots")
    valid = wide.valid(t, len(narrow))
    t, cfos, slots = t[valid], cfos[valid], slots[valid]
    chronological = np.argsort(t)
    t, cfos, slots = t[chronological], cfos[chronological], slots[chronological]
    key = f"{METHOD}/{burst_key}/{clock_number}"
    order = np.array(
        sorted(
            range(len(slots)),
            key=lambda i: hashlib.sha256(f"{key}/{slots[i]}".encode()).digest(),
        ),
        dtype=int,
    )
    mid = len(slots) // 2
    groups = [slots[order[:mid]].tolist(), slots[order[mid:]].tolist()]
    result = dict(
        epochs=len(slots),
        split=dict(
            method=METHOD,
            seed=key,
            burst=burst_key,
            clock=clock_number,
            groups=groups,
            group_indices={"early": 0, "late": 1},
        ),
    )
    if mid < 8:
        return dict(**result, low15=None, low16=None, status="fewer than 8 epochs per random group")
    if not wide.mr.narrow_coverage(cfos, wide.mr.SYNC_BW):
        return dict(
            **result, low15=None, low16=None, status="outside legacy measured ID/control band"
        )
    measured = frame_report(narrow, t, cfos, frame_order=order)
    decision = wide.decision(measured)
    decision.pop("control_and_target_fits")
    # Historical JSON uses "early"/"late" and "halves" for the two input groups.
    # Their physical membership, in scoring order, is recorded explicitly above.
    return {**result, **decision}
