"""Add qualified upper-bit predictions to the signed FULLSAMP04 physical frame roster."""

import numpy as np

from . import (
    fs05_diagnostics_motion,
    fullsamp04,
    fullsamp05_payload,
    motion_candidate,
    offset_measurements,
    offset_witness,
    xyz_decision_audit,
)
from . import fullsamp05_windows as windows

ALGORITHM = "FULLSAMP05"
AXES = "XYZ"
BITS = np.arange(64, dtype=np.uint64)


def reference_words(accepted, counter8, ledger, z04):
    """Rebuild the published signed 04 motion and conditional Z words on accepted clock slots."""
    index = {int(s): i for i, s in enumerate(accepted)}
    masks = np.zeros((len(accepted), 3), np.uint64)
    ones = np.zeros_like(masks)
    signs = z04["constant_sign_candidates"]
    z0, z1 = (sum(1 << v for v in signs[k]) for k in ("zero_indices", "one_indices"))
    if z0 & z1:
        raise ValueError("Conflicting baseline Z signs")
    for row in z04["frames"]:
        i = index[row["slot"]]
        physical = 8 * row["first_sample_counter"] + round(8 * row["fractional_sample"])
        if int(counter8[i]) != physical:
            raise ValueError("Baseline Z slot and physical counter differ")
        agree, value = int(row["agreeing_mask"], 16), int(row["agreeing_ones"], 16)
        masks[i, 2] = agree & ((value & z1) | (~value & z0))
        ones[i, 2] = int(masks[i, 2]) & z1
    for a, axis in enumerate("XY"):
        if axis not in ledger["axes"]:
            continue
        details = ledger["axes"][axis]
        for slot, mask, one in zip(
            ledger["slot"], details["corroborated_mask_hex"], details["one_bits_hex"], strict=True
        ):
            masks[index[slot], a], ones[index[slot], a] = int(mask, 16), int(one, 16)
    if np.any(ones & ~masks):
        raise ValueError("Baseline one bits outside its evidence mask")
    return masks, ones


def upper_words(signs):
    """Pack target and control upper signs into their actual bits in each axis word."""
    values = signs.reshape(len(signs), 4, 3, 16)

    def pack(bits):
        raw = np.ascontiguousarray(np.packbits(bits, axis=-1, bitorder="little"))
        return raw.view("<u2")[..., 0].astype(np.uint64) << 48

    return pack(values != 0), pack(values < 0)


def _counts(words):
    return (((words[..., None] >> BITS) & 1).sum(axis=0, dtype=np.int64)).tolist()


def _hex(words):
    return [f"{int(word):016x}" for word in words]


def summarize(base_mask, base_ones, native, core, strict, available):
    """Apply only the target union to reference blanks. Record independent strict support."""
    core_mask, core_ones = upper_words(core)
    strict_mask, strict_ones = upper_words(strict)
    axes = {}
    for a, axis in enumerate(AXES):
        m, o = base_mask[:, a], base_ones[:, a]
        proposal, value = core_mask[:, 0, a], core_ones[:, 0, a]
        strict_proposal, strict_value = strict_mask[:, 0, a], strict_ones[:, 0, a]
        added = np.zeros_like(m)
        added[native] = proposal & ~m[native]
        supported = m | added
        one = o.copy()
        one[native] |= added[native] & value
        strict_matched = supported[native] & strict_proposal & ~(one[native] ^ strict_value)
        strict_added = strict_matched & added[native]
        metrics = {
            "baseline": m,
            "promoted": supported,
            "added": added,
            "strict_added": strict_added,
            "strict_supported": strict_matched,
            "opposite": m[native] & proposal & (o[native] ^ value),
        }
        axes[axis] = dict(
            baseline_mask_hex=_hex(m),
            baseline_ones_hex=_hex(o),
            promoted_mask_hex=_hex(supported),
            promoted_ones_hex=_hex(one),
            core_mask_hex=_hex(proposal),
            core_ones_hex=_hex(value),
            strict_mask_hex=_hex(strict_proposal),
            strict_ones_hex=_hex(strict_value),
            counts_by_bit={name: _counts(words) for name, words in metrics.items()}
            | {"eligible": available[:, a].sum(axis=0).tolist()},
            placement_counts_by_bit={
                "core_upper": _counts(core_mask[:, :, a]),
                "agree_upper": _counts(strict_mask[:, :, a]),
            },
            placement_blank_counts_by_bit={
                "core_upper": _counts(core_mask[:, :, a] & ~m[native, None]),
                "agree_upper": _counts(strict_mask[:, :, a] & ~m[native, None]),
            },
        )
    return axes


def analyze(
    recording,
    number,
    observations,
    track,
    ledger04,
    z04,
    source,
    *,
    offset_clocks=None,
    decision_clocks=None,
    pregate=None,
    reader=None,
    shadow06=None,
    default06=False,
    selected07=None,
):
    """Analyze one native clock at fixed D24 without combining observations between clocks."""
    from . import fs05_diagnostics

    rate = int(source["sample_rate_hz"])
    if rate != 60_000_000 or source["duration_s"] != 1.0:
        raise ValueError("FULLSAMP05 requires a 60 MS/s one-second science view")
    starts = [
        (i, entry["target"]["sample_index"])
        for i, entry in enumerate(track["slots"])
        if entry["target"] and entry["target"]["accepted"]
    ]
    accepted = np.array([i for i, _ in starts], dtype=int)
    counters = np.array(
        [8 * int(source["first_sample_sequence"]) + round(8 * start) for _, start in starts],
        np.int64,
    )
    if len(np.unique(counters)) != len(counters):
        raise ValueError("Duplicate physical frame within one clock")
    slot = np.asarray(observations["slot"], int)
    native = np.searchsorted(accepted, slot)
    if (
        len(np.unique(slot)) != len(slot)
        or (native >= len(accepted)).any()
        or not np.array_equal(accepted[native], slot)
    ):
        raise ValueError("A native aperture does not match a unique accepted slot")
    relative = counters[native] - 8 * int(source["capture_first_sample_sequence"])
    time = relative / (8 * rate)
    fold = windows.receiver_folds(recording, relative)
    joint, common = fullsamp04.fields(observations)
    readers = [
        np.concatenate((xy, z[:, :, None, :]), axis=2)
        for xy, z in ((joint, observations["fields"]["z"]), (common, observations["short_z"]))
    ]
    soft = np.stack(readers, axis=1).reshape(len(slot), 2, 4, 192)
    if selected07 is not None:
        from . import fullsamp07_production

        selected07.append(
            fullsamp07_production.analyze_clock(
                recording,
                number,
                slot,
                counters[native],
                time,
                fold,
                readers[0],
                observations["bounded_secondary_placements"],
            )
        )
    if shadow06 is not None:
        from . import fullsamp06

        shadow06.append(
            fullsamp06.analyze_clock(
                recording,
                number,
                slot,
                counters[native],
                time,
                fold,
                soft.reshape(len(slot), 2, 4, 3, 64),
                profile=fullsamp06.RECOMMENDED if default06 else fullsamp06.ORIGINAL_PROFILE,
                bounded_secondary=observations["bounded_secondary"] if default06 else None,
            )
        )
    core, strict = windows.proposals(soft, time, fold)
    available = np.isfinite(soft).all((1, 2)).reshape(len(slot), 3, 64)
    base_mask, base_ones = reference_words(accepted, counters, ledger04, z04)
    prediction = None
    axes = summarize(base_mask, base_ones, native, core, strict, available)
    if offset_clocks is not None or decision_clocks is not None:
        address = {} if decision_clocks is not None else None
        if offset_witness.can_score(soft, fold):
            primary = np.ascontiguousarray(soft[:, 0].reshape(len(slot), 4, 3, 64), dtype=float)
            prediction = fs05_diagnostics_motion.held_forecast(time, fold, primary)
        witness = offset_witness.evaluate(
            soft, time, fold, slot, counters[native], forecast=prediction, audit=address
        )
        if offset_clocks is not None:
            offset_clocks.append(dict(clock=number, **witness))
        if decision_clocks is not None:
            measurements, alternates = offset_measurements.collect(
                recording, number, reader, track, observations, address
            )
            payload = fullsamp05_payload.score(
                pregate,
                slot,
                counters[native],
                soft,
                time,
                fold,
                core,
                base_mask[native],
                base_ones[native],
                z04,
                address,
                alternates,
                all_base_mask=base_mask,
            )
            decision_clocks.append(
                xyz_decision_audit.clock(
                    number,
                    source,
                    track,
                    axes,
                    witness,
                    address,
                    measurements,
                    payload,
                )
            )
    return dict(
        schema="leo.rooftop-fullsamp05-window-clock/v1",
        algorithm_name=ALGORITHM,
        baseline_algorithm=fullsamp04.ALGORITHM,
        recording=recording,
        clock=number,
        layout_bytes=24,
        bit_order="LSB 0 through MSB 63 on each axis",
        placement_names=list(motion_candidate.ARMS),
        random_fold_seed=windows.FOLD_SEED,
        accepted_frames=len(accepted),
        eligible_frames=len(slot),
        accepted_slot=accepted.tolist(),
        counter8=counters.tolist(),
        slot=slot.tolist(),
        folds=fold.tolist(),
        time_s=time.tolist(),
        axes=axes,
        experimental=fs05_diagnostics.experimental(
            soft,
            time,
            fold,
            slot,
            base_mask[native],
            base_ones[native],
            ledger04=ledger04,
            prediction=prediction,
        ),
    )
