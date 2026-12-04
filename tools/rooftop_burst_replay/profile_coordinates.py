"""Compare two preamble readouts of the nominal Code 5 Z field at the measured IF."""

from pathlib import Path

import numpy as np

from tools.rooftop_burst_replay import channel_reference, recovery_fields
from tools.rooftop_burst_replay.field_soft import BASE, LAYOUT, RECORD_OFFSETS, fields, record_soft


def bit_mask(bits):
    return np.packbits(bits, bitorder="little").tobytes()[::-1].hex()


def repeatability(short, joint, slots, burst, number, *, fold_labels=None):
    """Require both readouts to pass the same random-fold constant-sign gate with the same sign."""
    matched = np.isfinite(short).all(axis=1) & np.isfinite(joint).all(axis=1)
    results = [
        recovery_fields.constant_bits(
            np.where(matched[:, None, :], values, np.nan),
            slots,
            burst,
            number,
            fold_labels=fold_labels,
        )
        for values in (short, joint)
    ]
    zero, one = (
        sorted(set(results[0][key]).intersection(results[1][key]))
        for key in ("zero_indices", "one_indices")
    )
    return dict(
        zero_indices=zero,
        one_indices=one,
        supported_count=len(zero) + len(one),
        sss17=results[0],
        joint129=results[1],
    )


def measure(reader, track, data, observations, source, clock_number, *, fold_labels=None):
    """Report conditional D24 signs; a raw 64-tone read has no automatic coordinate-word credit."""
    slots = observations["slot"]
    joint = observations["fields"]["z"]
    precomputed = "short_z" in observations
    short = observations["short_z"] if precomputed else np.full_like(joint, np.nan)
    rows = []
    for i, (slot, shifts) in enumerate(zip(slots, observations["displacements"], strict=True)):
        if not data["eligible"][slot]:
            raise ValueError("Z readout requires a clean target and matching control apertures")
        event = track["slots"][slot]["target"]
        start, cfo = event["sample_index"], event["cfo_hz"]
        mask = reader.arc.covered(fields.DATA, cfo)
        covered = mask[BASE + 8 * LAYOUT + RECORD_OFFSETS["z"]]
        if not precomputed:
            target, early, late = [
                channel_reference.products(reader.samples, start + shift, cfo, reader.arc, "sss-17")
                for shift in (0, *shifts)
            ]
            four = np.stack((target[0], target[1], early[0], late[0]))
            short[i] = record_soft(four, mask)["z"]
        agree = short[i, 0] * joint[i, 0] > 0
        sample = int(np.floor(start))
        rows.append(
            dict(
                slot=int(slot),
                first_sample_counter=int(source["first_sample_sequence"]) + sample,
                fractional_sample=float(start - sample),
                in_band_mask=bit_mask(covered),
                agreeing_mask=bit_mask(agree),
                agreeing_ones=bit_mask(agree & (joint[i, 0] < 0)),
            )
        )
    tested = repeatability(
        short, joint, slots, Path(source["path"]).name, clock_number, fold_labels=fold_labels
    )
    return dict(
        directory_bytes=LAYOUT,
        bit_indices="Z63 MSB, Z0 LSB",
        matched_clean_frames=len(rows),
        frames=rows,
        constant_sign_candidates=tested,
    )
