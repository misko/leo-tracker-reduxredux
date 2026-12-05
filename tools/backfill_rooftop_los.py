"""Publish existing sealed FULLSAMP05 velocity diagnostics or reconcile out-of-order sightings."""

import argparse
import json
import sys
from pathlib import Path

from tools.rooftop_burst_replay.los_publication import BURST, QUEUE, awaiting_report, supplement


def reconcile(root):
    queue = root / "work" / QUEUE
    if not queue.is_dir():
        return
    for marker in sorted(queue.iterdir()):
        if not BURST.fullmatch(marker.name):
            continue
        try:
            waiting = json.loads(marker.read_bytes())
            if any(awaiting_report(root, name) for name in waiting if BURST.fullmatch(name)):
                continue
            status = supplement(root, marker.name)
            if status != "pending":
                marker.unlink(missing_ok=True)
        except (OSError, KeyError, ValueError) as exc:
            print(f"{marker.name}: LOS history reconciliation: {exc}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/srv/bulk/leo/rooftop-minute"))
    parser.add_argument("recording", nargs="+")
    args = parser.parse_args()
    for name in args.recording:
        print(name, supplement(args.root, name), flush=True)
