"""Retain replayable signed XYZ measurements for address witnesses and matched controls."""

import base64
import hashlib
import zlib

import numpy as np

from . import channel_reference, field_soft
from .offset_witness import ALTERNATES, PLACEMENTS
from .payload import fields

READERS = ("joint-129", "sss-17")
OFFSETS = np.concatenate([field_soft.RECORD_OFFSETS[k] for k in "xyz"])


def _classification(frame):
    if any(bank["witnessed"] for bank in frame["banks"]):
        return "witnessed"
    if any(
        bank["reason"] not in ("target_prefers_other_layout", "alternate_below_threshold")
        or bank["best_bytes"][0] == bank["candidate_bytes"]
        for bank in frame["banks"]
    ):
        return "rejected"
    return "ordinary"


def sample(recording, clock, frames, per_stratum=4):
    """Keep all witnessed frames and a reproducible bounded comparison in the other strata."""
    strata = {key: [] for key in ("witnessed", "rejected", "ordinary")}
    for row in frames:
        strata[_classification(row)].append(row)
    chosen = {r["slot"] for r in strata["witnessed"]}
    for key in ("rejected", "ordinary"):

        def rank(row, stratum=key):
            token = f"fs05-address-read-v1|{recording}|{clock}|{stratum}|{row['counter8']}"
            return hashlib.sha256(token.encode()).digest()

        chosen.update(row["slot"] for row in sorted(strata[key], key=rank)[:per_stratum])
    return chosen, {key: len(rows) for key, rows in strata.items()}


def _guard(mask, directory):
    return mask[field_soft.BASE + 8 * directory + OFFSETS]


def _mask_string(bits):
    return np.packbits(bits, bitorder="little").tobytes()[::-1].hex()


def read_frame(reader, target, shifts, directories):
    """Reassign physical carriers including halo, applying the destination axis normalization."""
    start, cfo = target["sample_index"], target["cfo_hz"]
    mask = reader.arc.covered(fields.DATA, cfo)
    grids = [
        channel_reference.grids(reader.samples, start + shift, cfo, reader.arc)
        for shift in (0, *shifts)
    ]
    rows = {d: [] for d in directories}
    for method in READERS:
        a, b, c = [channel_reference.masked_products(grid, mask, method) for grid in grids]
        four = np.stack((a[0], a[1], b[0], c[0]))
        for d in directories:
            bounded = field_soft.record_soft(four, mask, directory_bytes=d)
            xy = (
                field_soft.record_soft(four, mask, directory_bytes=d, bounded=False)
                if method == "sss-17"
                else bounded
            )
            rows[d].append(np.concatenate((xy["x"], xy["y"], bounded["z"]), axis=-1))
    return {d: (np.stack(rows[d]), _guard(mask, d)) for d in directories}


def _encode(values):
    data = np.ascontiguousarray(values, dtype="<f8").tobytes()
    return base64.b64encode(zlib.compress(data, level=1)).decode("ascii")


def decode_values(encoded):
    """Decode a retained raw signed projection block; NaN is an unavailable read."""
    return np.frombuffer(zlib.decompress(base64.b64decode(encoded)), dtype="<f8").reshape(2, 4, 192)


def collect(recording, clock, reader, track, observations, address):
    """Read selected physical frames once for storage and held-payload checks."""
    selected, population = sample(recording, clock, address["frames"])
    report = dict(
        status=address["status"],
        stratum_population=population,
        comparison_sample_cap=4,
        sampling=(
            "all witnessed; smallest SHA256(fs05-address-read-v1|recording|clock|stratum|counter8)"
            " per comparison stratum"
        ),
        readers=list(READERS),
        placements=list(PLACEMENTS),
        shape=[2, 4, 192],
        bit_order="X0..63, Y0..63, Z0..63; bit 0 LSB, bit 63 MSB",
        soft_encoding=(
            "base64 of zlib-compressed C-order little-endian float64; "
            "NaN unavailable, positive favors zero"
        ),
        normalization=(
            "joint-129 bounded phase cosine XYZ; sss-17 phase cosine XY and bounded phase cosine Z"
        ),
        guard_encoding="192-bit hex integer, X0 at bit 0, Z63 at bit 191",
        frames=[],
    )
    supported = {}
    shift_by_slot = dict(zip(observations["slot"], observations["displacements"], strict=True))
    for frame in address["frames"]:
        slot = frame["slot"]
        target = track["slots"][slot]["target"]
        directories = sorted({field_soft.LAYOUT, *(b["candidate_bytes"] for b in frame["banks"])})
        mask = reader.arc.covered(fields.DATA, target["cfo_hz"])
        frame["guard_masks"] = {
            str(d): _mask_string(_guard(mask, d)) for d in (field_soft.LAYOUT, *ALTERNATES)
        }
        if slot not in selected:
            continue
        shifts = shift_by_slot[slot]
        values = read_frame(reader, target, shifts, directories)
        witnessed = {b["directory_bytes"] for b in frame["banks"] if b["witnessed"]}
        supported.update({(slot, d): values[d] for d in witnessed})
        report["frames"].append(
            dict(
                slot=slot,
                counter8=frame["counter8"],
                fold=frame["fold"],
                stratum=_classification(frame),
                control_offsets_samples=np.asarray(shifts, dtype=int).tolist(),
                reads={
                    str(d): dict(guard_mask=frame["guard_masks"][str(d)], soft=_encode(soft))
                    for d, (soft, _) in values.items()
                },
            )
        )
    return report, supported
