"""Byte addresses supported by sealed direct and held-marker ledgers on a rooftop second."""

import hashlib
import json
from collections import Counter, defaultdict
from functools import cache

NOMINAL = 24
DIRECTORIES = (20, 24, 32, 36, 40, 48, 52, 60)
WITNESSES = "xyz-offset-witnesses.json"
INVALID = (OSError, ValueError, TypeError, KeyError)


def starts(directory):
    # The record is offset by 60 bits from the directory end, then three 64-bit fields.
    return {axis: directory + 7 + 8 * i for i, axis in enumerate("XYZ")}


def layouts(counts):
    return [
        dict(directory_bytes=d, delta_bytes=d - NOMINAL, frames=n, axis_start_bytes=starts(d))
        for d, n in sorted(counts.items())
    ]


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError("Frame or marker index outside its published range")
    return value


def directory(row):
    value = row["directory_bytes"]
    if type(value) is not int or value not in DIRECTORIES:
        raise ValueError("Unknown directory length")
    return value


def slot_roster(ledger, accepted_frames):
    slots, counters = ledger["accepted_slot"], ledger["counter8"]
    if not (
        len(slots) == len(counters) == len(set(slots)) == len(set(counters)) == accepted_frames
    ):
        raise ValueError("Incomplete physical slot roster")
    return dict(zip(slots, counters, strict=True))


def sealed_projection(recording, clocks, seal, read):
    def load(name):
        raw = read(name)
        if hashlib.sha256(raw).hexdigest() != seal["full/" + name]:
            raise ValueError("Offset evidence differs from its artifact seal")
        return json.loads(raw)

    @cache
    def roster():
        fusion = load("fullsamp05.json")
        if fusion["recording"] != recording or fusion["schema"] != "leo.rooftop-fullsamp05/v1":
            raise ValueError("Wrong recording in physical slot roster")
        return clock_index(fusion["clocks"], clocks)

    counts = Counter()
    direct = []
    for clock in clocks:
        n, accepted = clock["clock"], clock["accepted_frames"]
        result = dict(clock=n, accepted_frames=accepted)
        try:
            filename = f"clock-{n:02d}-fullsamp04-direct-records.json"
            meta = clock["direct"]
            if meta.get("artifact") != filename:
                raise ValueError("No matching direct layout ledger for this clock")
            records = load(filename)["marker_qualified_layout_rows"]
            if (
                not isinstance(records, list)
                or len(records) != meta["marker_qualified_layout_rows"]
            ):
                raise ValueError("Inconsistent direct layout counts")
            frames = []
            if records:
                slots = slot_roster(roster()[n], accepted)
                for row in records:
                    slot = row["slot"]
                    if (
                        type(slot) is not int
                        or slot not in slots
                        or row["marker"]["status"] != "marker_gate_passed"
                    ):
                        raise ValueError("Direct marker row lacks physical slot or marker support")
                    frames.append(
                        dict(slot=slot, directory_bytes=directory(row), counter8=slots[slot])
                    )
                if len({row["slot"] for row in frames}) != len(frames):
                    raise ValueError("More than one qualified direct layout on one slot")
            local = Counter(row["directory_bytes"] for row in frames)
            result.update(
                status="available",
                marker_supported_frames=len(frames),
                unresolved_frames=accepted - len(frames),
                layouts=layouts(local),
                frames=sorted(frames, key=lambda row: row["slot"]),
            )
            counts.update(local)
        except INVALID:
            result.update(
                status="unavailable",
                marker_supported_frames=None,
                unresolved_frames=None,
                layouts=[],
                frames=[],
            )
        direct.append(result)
    missing = sum(row["status"] == "unavailable" for row in direct)
    status = "available" if not missing else "unavailable" if missing == len(clocks) else "partial"
    total = sum(row["accepted_frames"] for row in direct)
    evidence = dict(
        reference_directory_bytes=NOMINAL,
        nominal_axis_start_bytes=starts(NOMINAL),
        field_start_bit_in_byte=4,
        status=status,
        accepted_clock_frames=total,
        marker_supported_frames=None if missing else counts.total(),
        unresolved_frames=None if missing else total - counts.total(),
        layouts=layouts(counts),
        clocks=direct,
    )
    if "full/" + WITNESSES in seal:
        try:
            document = load(WITNESSES)
            if (
                document["schema"] != "leo.rooftop-xyz-offset-witnesses/v1"
                or document["recording"] != recording
            ):
                raise ValueError("Wrong offset witness schema or recording")
            evidence["held_marker_candidates"] = held_projection(document["clocks"], clocks, roster)
        except INVALID:
            evidence["held_marker_candidates"] = dict(
                status="unavailable",
                eligible_frames=None,
                supported_frames=None,
                conflicting_frames=None,
                layouts=[],
                clocks=[],
            )
    return evidence


def clock_index(rows, clocks):
    index = {row["clock"]: row for row in rows}
    if len(index) != len(rows) or set(index) != {c["clock"] for c in clocks}:
        raise ValueError("Offset ledger has a different clock roster")
    return index


def held_projection(rows, clocks, roster):
    indexed = clock_index(rows, clocks)
    counts, results = Counter(), []
    for clock in clocks:
        n = clock["clock"]
        native, held = roster()[n], indexed[n]
        slots = slot_roster(native, clock["accepted_frames"])
        eligible = held["eligible_slots"]
        state = held["status"]
        if (
            state not in ("scored", "insufficient_frames", "incomplete_nominal_aperture")
            or held["native_frames"] != len(native["slot"])
            or held["scored_frames"] != len(eligible)
            or eligible != (native["slot"] if state == "scored" else [])
            or len(set(eligible)) != len(eligible)
            or not set(eligible) <= slots.keys()
        ):
            raise ValueError("Held evidence has a different eligible-frame roster")
        by_slot = defaultdict(dict)
        for row in held["witnesses"]:
            s, parity, d = row["slot"], integer(row["parity"], 0, 1), directory(row)
            if type(s) is not int or s not in eligible or parity in by_slot[s] or d == NOMINAL:
                raise ValueError("Invalid alternate-layout witness")
            if row["counter8"] != slots[s]:
                raise ValueError("Witness hardware counter differs from its frame")
            by_slot[s][parity] = (d, integer(row["marker_signs"], 4, 64))
        frames, conflicts = [], 0
        for s, support in sorted(by_slot.items()):
            ds = {d for d, _ in support.values()}
            if len(ds) > 1:
                conflicts += 1
                continue
            parities = sorted(support)
            frames.append(
                dict(
                    slot=s,
                    counter8=slots[s],
                    directory_bytes=ds.pop(),
                    parities=parities,
                    marker_signs=[support[p][1] for p in parities],
                )
            )
        local = Counter(row["directory_bytes"] for row in frames)
        counts.update(local)
        results.append(
            dict(
                clock=n,
                status=state,
                eligible_frames=len(eligible),
                supported_frames=len(frames),
                conflicting_frames=conflicts,
                layouts=layouts(local),
                frames=frames,
            )
        )
    return dict(
        status="available",
        eligible_frames=sum(c["eligible_frames"] for c in results),
        supported_frames=counts.total(),
        conflicting_frames=sum(c["conflicting_frames"] for c in results),
        layouts=layouts(counts),
        clocks=results,
    )
