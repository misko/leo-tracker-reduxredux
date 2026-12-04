"""Recover algebraically identifiable source bits in a second, partially visible H2 block."""

from collections import defaultdict
from functools import lru_cache

import numpy as np

from . import allocation_header as header

# A separate block already selected the count. Two further blocks are tested.
LEVEL = 0.001 / 2
MIN_TESTED = int(np.ceil(-np.log2(LEVEL)))
INPUT = np.arange(32)
EQUATIONS = np.array(
    [
        sum(1 << (t - lag) for lag in range(7) if 0 <= t - lag < 32 and g & (1 << lag))
        for t in range(38)
        for g in header.GENERATORS
    ],
    dtype=np.uint32,
)
DEPENDENCIES = (EQUATIONS[:, None] >> INPUT) & 1


def reduce_equation(value, basis):
    while value and basis[value.bit_length() - 1]:
        value ^= basis[value.bit_length() - 1]
    return value


@lru_cache(maxsize=256)
def identifiable(coverage):
    """Retain held equations and individual bits determined by either training-stream pair."""
    visible = np.frombuffer(coverage, dtype=bool)
    masks = []
    inputs = np.ones(32, dtype=bool)
    for held in range(3):
        witness = np.arange(114) % 3 == held
        basis = [0] * 32

        for equation in EQUATIONS[visible & ~witness]:
            residual = reduce_equation(int(equation), basis)
            if residual:
                basis[residual.bit_length() - 1] = residual
        mask = visible.copy()
        mask[witness] &= [reduce_equation(int(eq), basis) == 0 for eq in EQUATIONS[witness]]
        masks.append(mask)
        inputs &= [reduce_equation(1 << bit, basis) == 0 for bit in range(32)]
    return masks, inputs


def packed(bits):
    return int.from_bytes(np.packbits(bits, bitorder="little").tobytes(), "little")


def assess(rows, visible):
    """Check all three held generators and their local support for each reported bit."""
    valid = np.isfinite(rows[:, visible]).all(axis=1)
    rows = np.where(np.isfinite(rows), rows, 0)
    masks, inputs = identifiable(visible.tobytes())
    keep = np.broadcast_to(inputs, (len(rows), 32)).copy()
    bits = np.zeros_like(keep)
    diagnostics = []
    for held, mask in enumerate(masks):
        witness = mask & (np.arange(114) % 3 == held)
        if witness.sum() < MIN_TESTED or not inputs.any():
            return [None] * len(rows)
        words, agree, total = header.decode(rows, mask, held)
        read = np.unpackbits(words, axis=1, bitorder="little")
        if held == 0:
            bits[:] = read
        else:
            keep &= bits == read
        valid &= (total >= MIN_TESTED) & (header.TAIL[total, agree] <= LEVEL)
        train = (mask & ~witness).reshape(38, 3)
        real = header.project(rows.reshape(-1, 38, 3), train).reshape(-1, 114)
        signs = 2 * ((read @ DEPENDENCIES.T) % 2) - 1
        usable = (real != 0) & witness
        opportunities = usable.astype(int) @ DEPENDENCIES
        matches = ((real * signs > 0) & usable).astype(int) @ DEPENDENCIES
        keep &= (opportunities >= 3) & (4 * matches >= 3 * opportunities)
        diagnostics.append(np.column_stack((agree, total)))
    return [
        dict(
            mask_lsb0=packed(k),
            ones_lsb0=packed(k & b),
            held_agree_tested=[d[i].tolist() for d in diagnostics],
        )
        if valid[i] and k.any()
        else None
        for i, (k, b) in enumerate(zip(keep, bits, strict=True))
    ]


def min_blocks(word, mask):
    """Use only observed bits of the declared length. Two blocks are mandatory."""
    observed = (mask >> 8) & 15
    return min((n for n in range(2, 16) if n & observed == (word >> 8) & observed), default=2)


def batch(grids, visible, baseline):
    """Apply the same selected count to the target and fourteen wrong placements."""
    grouped = defaultdict(list)
    for index, row in enumerate(baseline):
        if row["status"] in ("structural_only", "supported_word"):
            grouped[row["code5_count"], row["header_block"]].append(index)
    columns = np.flatnonzero(visible)
    frames = []
    for (count, winner), ix in grouped.items():
        raw = grids.reshape(len(baseline), len(header.TIME_PLACEMENTS), *grids.shape[1:])[ix]
        chosen = [
            dict(
                slot=baseline[i]["slot"],
                code5_count=count,
                baseline_block=winner,
                baseline_status=baseline[i]["status"],
                minimum_blocks=2,
                blocks=[],
            )
            for i in ix
        ]
        for frame, i in zip(chosen, ix, strict=True):
            if winner == 0:
                frame["minimum_blocks"] = min_blocks(
                    baseline[i]["supported_ones_lsb0"], baseline[i]["supported_mask_lsb0"]
                )
        for block in sorted({0, 1, 2} - {winner}):
            if block == 2 and all(f["minimum_blocks"] <= 2 for f in chosen):
                continue
            trials = [dict() for _ in chosen]
            nominal = header.STARTS[count - 2] % 1004 + 114 * block + np.arange(114)
            observable = packed(identifiable(visible[nominal].tobytes())[1])
            for arm, shift in zip(header.ARMS, (0, 0, 2, -2, 0), strict=True):
                sites = nominal + shift
                mask = visible[sites]
                if mask.sum() < 3 * MIN_TESTED:
                    continue
                take = np.minimum(np.searchsorted(columns, sites), len(columns) - 1)
                values = raw[:, :, 2 * (count - 2) + int(arm == "following_symbol")][:, :, take]
                if arm == "inverted":
                    values = -values
                outputs = assess(values.reshape(-1, 114), mask)
                for j, out in enumerate(outputs):
                    if out is not None:
                        frame, time = divmod(j, len(header.TIME_PLACEMENTS))
                        trials[frame][header.TIME_PLACEMENTS[time] + "/" + arm] = out
            for f, reads in zip(chosen, trials, strict=True):
                if block >= f["minimum_blocks"]:
                    continue
                good = reads.pop("target/target", None)
                accepted = good if good and not reads else None
                f["blocks"].append(
                    dict(
                        block=block,
                        visible_coded_tones=int(visible[nominal].sum()),
                        identifiable_source_mask_lsb0=observable,
                        target=good,
                        controls=reads,
                        mask_lsb0=accepted["mask_lsb0"] if accepted else 0,
                        ones_lsb0=accepted["ones_lsb0"] if accepted else 0,
                    )
                )
                if block == 0 and accepted:
                    f["minimum_blocks"] = min_blocks(accepted["ones_lsb0"], accepted["mask_lsb0"])
        frames.extend(chosen)
    return frames
