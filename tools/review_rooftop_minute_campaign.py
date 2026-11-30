"""Compare the first 24 hours of a randomized rooftop plan using published minute records."""

import argparse
import json
import os
import tempfile
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

DAY_NS = 86_400_000_000_000
PACIFIC = ZoneInfo("America/Los_Angeles")
CELLS = [(c, g) for c in range(1, 5) for g in ("manual", "slow_attack")]


def read_history(base, first_ns, end_ns):
    # Start immediately above the last possible window ID in the interval. This also bounds
    # the scan when the report is reproduced weeks later.
    before = datetime.fromtimestamp(end_ns // 10**9 + 1, UTC).strftime("%Y%m%dT%H%M%SZ")
    while before:
        query = urlencode({"limit": 100, "before": before})
        with urlopen(base.rstrip("/") + "?" + query, timeout=60) as response:
            page = json.load(response)
        for row in page["items"]:
            if first_ns <= row["scheduled_utc_ns"] < end_ns:
                yield row
        if not page["items"] or min(r["scheduled_utc_ns"] for r in page["items"]) < first_ns:
            return
        next_before = page["next_before"]
        if next_before and next_before >= before:
            raise ValueError("minute-burst history did not advance")
        before = next_before


def tally(rows, plan_id):
    stats = {cell: Counter() for cell in CELLS}
    blocks = defaultdict(set)
    seen = set()
    for row in rows:
        if row.get("plan_id") != plan_id:
            continue
        cell = row["planned_channel"], row["planned_gain_mode"]
        ordinal = row["plan_ordinal"]
        if cell not in stats or type(ordinal) is not int or ordinal < 0 or ordinal in seen:
            raise ValueError(f"invalid randomized assignment for {row['id']}")
        seen.add(ordinal)
        block = blocks[ordinal // len(CELLS)]
        if cell in block:
            raise ValueError(f"repeated channel/gain cell in block for {row['id']}")
        block.add(cell)
        count = stats[cell]
        count["scheduled"] += 1
        if row["capture_status"] != "verified":
            continue
        if (row["channel"], row["gain_mode"]) != cell:
            raise ValueError(f"verified channel/gain disagrees with plan for {row['id']}")
        count["verified"] += 1
        if row["status"] not in ("no_clock", "analyzed"):
            continue
        count["published"] += 1
        count["with_clock"] += int(row["clock_count"] > 0)
        count["frames"] += row["accepted_frames"]
        count["with_id"] += int(bool(row["confirmed_ids"]))
        count["with_x"] += int(row["stable_x_bits"] > 0)
        count["x_calls"] += row["stable_x_bits"]
    return (
        stats,
        sum(len(v) == len(CELLS) for v in blocks.values()),
        (max(seen) + 1 - len(seen) if seen else 0),
    )


def report(rows, plan_id, start_ns):
    stats, complete, missing = tally(rows, plan_id)

    def local(ns):
        return datetime.fromtimestamp(ns / 10**9, PACIFIC).isoformat(timespec="seconds")

    lines = [
        "# Rooftop channel and gain comparison",
        "",
        f"Plan `{plan_id}` runs from {local(start_ns)} up to {local(start_ns + DAY_NS)} "
        "for this comparison. Times are Pacific. Window membership uses scheduled time.",
        "",
        f"Recorded {complete} complete randomized blocks of eight. "
        f"{missing} earlier slot ordinals are missing from the available history.",
        "",
        "| Channel | Gain | Scheduled | Verified | Published | With clock | Frame starts | "
        "With ID | ID yield per scheduled window | With X | X bit calls |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for (channel, gain), c in stats.items():
        name = "30 dB manual" if gain == "manual" else "Slow AGC"
        rate = f"{c['with_id'] / c['scheduled']:.1%}" if c["scheduled"] else "—"
        lines.append(
            f"| {channel} | {name} | {c['scheduled']} | {c['verified']} | {c['published']} | "
            f"{c['with_clock']} | {c['frames']} | {c['with_id']} | {rate} | "
            f"{c['with_x']} | {c['x_calls']} |"
        )
    lines.extend(
        [
            "",
            "ID yield counts windows with at least one confirmed ID. X bit calls count accepted "
            "bit positions across clocks and windows. "
            "Verified windows awaiting analysis contribute to the scheduled denominator. Check the "
            "verified and published columns before interpreting the ID yield.",
        ]
    )
    return "\n".join(lines) + "\n"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--api", default="http://127.0.0.1:8090/api/v1/minute-bursts")
    cli.add_argument("--plan-id", required=True)
    cli.add_argument("--start-ns", required=True, type=int)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    rows = read_history(args.api, args.start_ns, args.start_ns + DAY_NS)
    body = report(rows, args.plan_id, args.start_ns)
    with tempfile.NamedTemporaryFile(mode="w", dir=args.output.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
            os.chmod(tmp, 0o640)
            os.replace(tmp, args.output)
        finally:
            tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
