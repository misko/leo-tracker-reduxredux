"""Publish separately coded later-header evidence for original strict 60 MS/s frames."""

import json
from collections import Counter, defaultdict

import numpy as np
from matplotlib.colors import ListedColormap
from matplotlib.figure import Figure
from matplotlib.patches import Patch

from . import allocation_header as header
from . import channel_reference as channel
from . import header_fragments
from .payload import HALF_WIDTH

METHOD = "later-header-reciprocal-generators-v1"
CONTROL_NAMES = tuple(
    f"{time}/{arm}"
    for time in header.TIME_PLACEMENTS
    for arm in header.ARMS
    if (time, arm) != ("target", "target")
)


def classify(slot, times, cfo, calls):
    controls = {
        f"{time}/{arm}": candidates
        for time, arms in zip(header.TIME_PLACEMENTS, calls, strict=True)
        for arm, candidates in arms.items()
        if (time, arm) != ("target", "target")
    }
    target = calls[0].get("target", [])
    row = dict(
        slot=slot,
        starts=times,
        cfo_hz=cfo,
        target=target,
        controls=controls,
        supported_mask_lsb0=0,
        supported_ones_lsb0=0,
    )
    if not target:
        return dict(row, status="no_candidate")
    if controls:
        return dict(row, status="control_veto")
    if len(target) != 1:
        return dict(row, status="ambiguous")
    candidate = target[0]
    row.update(code5_count=candidate["code5_count"], header_block=candidate["header_block"])
    if not candidate["all_three"]:
        return dict(row, status="structural_only")
    return dict(
        row,
        status="supported_word",
        supported_mask_lsb0=0xFFFFFFFF,
        supported_ones_lsb0=int.from_bytes(bytes.fromhex(candidate["wire_bytes_hex"]), "little"),
    )


def measure(reader, track, plan, competing, *, fragment_rows=None):
    groups = defaultdict(list)
    rows = []
    lo = channel.FRACTIONAL_APERTURE[0]
    hi = int(header.basis(reader.arc.center_bin)[0].max()) + HALF_WIDTH
    others = np.asarray([event[0] for event in competing])
    for index, shifts in zip(np.flatnonzero(plan["eligible"]), plan["control_shifts"], strict=True):
        slot = int(index)
        frame = track["slots"][slot]["target"]
        start, cfo = float(frame["sample_index"]), float(frame["cfo_hz"])
        if not np.isfinite(shifts).all():
            rows.append(
                dict(
                    slot=slot,
                    cfo_hz=cfo,
                    status="missing_controls",
                    supported_mask_lsb0=0,
                    supported_ones_lsb0=0,
                )
            )
            continue
        times = start + np.r_[0, shifts]
        if times.min() + lo < 0 or times.max() + hi >= len(reader.samples):
            reason = "capture_boundary"
        elif np.any(abs(times[:, None] - others) <= hi - lo):
            reason = "competing_aperture"
        elif np.any(
            reader.rails.searchsorted(np.ceil(times + lo))
            != reader.rails.searchsorted(np.floor(times + hi), "right")
        ):
            reason = "adc_rail"
        else:
            visible = reader.arc.covered(channel.DATA, cfo)
            groups[visible.tobytes()].append((slot, times.tolist(), cfo))
            continue
        rows.append(
            dict(
                slot=slot,
                starts=times.tolist(),
                cfo_hz=cfo,
                status=reason,
                supported_mask_lsb0=0,
                supported_ones_lsb0=0,
            )
        )
    for raw, events in groups.items():
        visible = np.frombuffer(raw, dtype=bool)
        columns = np.flatnonzero(visible)
        # Limit peak memory on multi-clock captures and batch disjoint placements
        # into the same Viterbi evaluation without combining their observations.
        for first in range(0, len(events), 64):
            batch = events[first : first + 64]
            grids = np.stack(
                [
                    header.read_grid(reader.samples, time, cfo, reader.arc, columns)
                    for _, times, cfo in batch
                    for time in times
                ]
            )
            calls = header.screen(grids, visible)
            classified = [
                classify(slot, times, cfo, calls[3 * j : 3 * j + 3])
                for j, (slot, times, cfo) in enumerate(batch)
            ]
            rows.extend(classified)
            if fragment_rows is not None:
                fragment_rows.extend(header_fragments.batch(grids, visible, classified))
    return sorted(rows, key=lambda r: r["slot"])


def render(path, rows, slots, clock):
    accepted = [row for row in rows if row["status"] == "supported_word"]
    if not accepted:
        return False
    values = np.zeros((slots, 64), np.uint8)
    for row in accepted:
        first = 32 * row["header_block"]
        word = row["supported_ones_lsb0"]
        values[row["slot"], first : first + 32] = [1 + ((word >> b) & 1) for b in range(32)]
    fig = Figure(figsize=(11, 5), constrained_layout=True)
    colors = ["#ebeff2", "#315386", "#e98c37"]
    for block, ax in enumerate(fig.subplots(1, 2, sharey=True)):
        data = values[:, 32 * block : 32 * (block + 1)][:, ::-1]
        ax.imshow(
            data,
            cmap=ListedColormap(colors),
            vmin=0,
            vmax=2,
            interpolation="nearest",
            aspect="auto",
        )
        ax.set_title(f"H2 block {block} · wire bytes {4 * block}–{4 * block + 3}")
        ax.set_xticks([0, 7, 15, 23, 31], ["31 MSB", "24", "16", "8", "0 LSB"])
        ax.set_xlabel("Bit in the 32-bit word")
        if block == 0:
            ax.set_ylabel("Frame slot")
    fig.suptitle(f"Clock {clock} · later header words with three reciprocal checks", fontsize=15)
    fig.legend(
        handles=[
            Patch(color=color, label=label)
            for color, label in zip(colors, ("Unresolved", "Bit 0", "Bit 1"), strict=True)
        ],
        loc="outside lower center",
        ncols=3,
    )
    fig.savefig(path, dpi=140)
    return True


def publish(
    staging, reader, track, plan, others, source, clock, channel_number, *, fragment_rows=None
):
    rows = measure(reader, track, plan, others, fragment_rows=fragment_rows)
    counts = Counter(r["status"] for r in rows)
    tested = [r for r in rows if "target" in r]
    controls = Counter(k for r in tested for k in r["controls"])
    stem = f"clock-{clock:02d}-allocation-header"
    summary = dict(
        method=METHOD,
        strict=sum(bool(s.get("target") and s["target"]["accepted"]) for s in track["slots"]),
        eligible=len(rows),
        tested=len(tested),
        structural_only=counts["structural_only"],
        supported_words=counts["supported_word"],
        ambiguous=counts["ambiguous"],
        vetoed=counts["control_veto"],
        control_hits={name: controls[name] for name in CONTROL_NAMES},
        artifact=f"{stem}.json",
    )
    if render(staging / f"{stem}.png", rows, len(track["slots"]), clock):
        summary["plot"] = f"{stem}.png"
    detail = dict(
        schema="leo.rooftop-allocation-header/v1",
        manifest_sha256=source["manifest_sha256"],
        clock=clock,
        channel=channel_number,
        actual_if_hz=source["center_hz"],
        **summary,
        placements=list(header.TIME_PLACEMENTS),
        generators=list(header.GENERATORS),
        block_bit_order="LSB0 within each block; wire byte 0 is least significant",
        witness_minimum=header.MIN_WITNESS,
        screening_tail=header.THRESHOLD,
        searched_code5_counts=list(header.COUNTS),
        crc_checked=False,
        rows=rows,
    )
    (staging / summary["artifact"]).write_text(
        json.dumps(detail, separators=(",", ":"), allow_nan=False) + "\n"
    )
    return summary
