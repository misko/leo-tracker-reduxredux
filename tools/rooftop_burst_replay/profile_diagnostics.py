"""Assemble sealed timing and capture-coverage plots for a verified one-second analysis."""

import json
import re

from tools.rooftop_burst_replay import buffer_timeline, minute_clock_curves

SCHEDULED_WINDOW = re.compile(r"(\d{8}T\d{6}Z)-0[123]")
CYCLE = re.compile(r"\d{8}T\d{6}Z")


def cycle_rows(station_root, recording):
    """Read the current handoff and nearest preceding populated triplet, when archived."""
    if station_root is None:
        return []
    match = SCHEDULED_WINDOW.fullmatch(recording.name)
    if not match or recording.parent != station_root.resolve() / "recordings":
        raise ValueError("scheduled diagnostics require a recording from this station archive")
    cycle = match[1]
    attempts = station_root / "attempts"

    def rows_for(name):
        try:
            handoff = json.loads((attempts / name / "handoff.json").read_bytes())
        except FileNotFoundError:
            return []
        return buffer_timeline.cycle_rows_from_handoff(name, handoff)

    current = rows_for(cycle)
    if not current:
        return []
    previous = sorted(
        (p.name for p in attempts.iterdir() if p.name < cycle and CYCLE.fullmatch(p.name)),
        reverse=True,
    )
    for older in previous:
        prior = rows_for(older)
        if prior:
            return [*prior[-1:], *current]
    return current


def publish(output, recording, receipt, *, station_root=None):
    ledger = json.loads((output / "full/synchronization.json").read_bytes())
    minute_clock_curves.render_clock_curves(
        ledger["synchronization"],
        ledger["source"],
        output / "full",
        diagnostics=json.loads((output / "full/velocity-diagnostics.json").read_bytes()),
    )
    buffer_timeline.publish(
        output, recording, receipt, cycle_rows=cycle_rows(station_root, recording)
    )
