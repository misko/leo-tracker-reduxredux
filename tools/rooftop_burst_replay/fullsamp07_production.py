"""FULLSAMP07 recording-local XYZ fitting and held-frame RF evidence."""

import numpy as np

from . import fullsamp07 as clock_rf
from . import fullsamp07_alternate as alternate

ALGORITHM = "FULLSAMP07"
METHOD = "joint-xyz-pair-velocity-symmetric-fallback-d24-v1"
SCHEMA = "leo.rooftop-fullsamp07-clock/v1"
SOURCES = (*alternate.FAMILIES, "unavailable")


def _scores(values):
    return [float(x) if np.isfinite(x) else None for x in values]


def _source(index):
    return alternate.FAMILIES[index] if index >= 0 else "unavailable"


def analyze_clock(recording, clock, slot, counter8, time_s, fold, primary, secondary):
    """Predict held physical frames from their complement, independent of spacecraft identity."""
    observations = clock_rf._observations(
        recording, slot, counter8, time_s, fold, primary, secondary
    )
    slot, counter8, time_s, fold, primary, secondary, clean = observations
    counts = np.bincount(fold[clean], minlength=4)
    states = np.full((4, 3, 3), np.nan)
    details = [dict(source="unavailable") for _ in range(4)]
    if counts.sum() >= clock_rf.MIN_FRAMES and counts.min() >= clock_rf.MIN_PER_FOLD:
        for k in range(4):
            train = clean & (fold != k)
            t = time_s[train]
            millis = np.rint(t * 480_000_000).astype(np.int64) // 480_000
            readers = np.stack((primary[train], secondary[train]), axis=1)
            trial = alternate.fit(recording, t - clock_rf.MIDPOINT_S, millis, readers)
            winner = trial["winner"]
            if winner >= 0:
                states[k] = trial["states"][winner]
            details[k] = dict(
                source=_source(winner),
                eligible_sources=[
                    name
                    for name, ok in zip(alternate.FAMILIES, trial["eligible"], strict=True)
                    if ok
                ],
                candidate_scores=_scores(trial["raw_scores"]),
                velocity_gates=[
                    dict(
                        pair=pair,
                        outer_anchor=_source(trial["anchor_index"][j]),
                        inner_anchor=_source(trial["inner_anchor_index"][j]),
                        inner_gain=_scores(trial["inner_delta"][j]),
                        outer_gain=_scores(trial["outer_delta"][j]),
                        outcome=str(trial["reason"][j]),
                    )
                    for j, pair in enumerate(alternate.FAMILIES[:3])
                ],
            )
    result = clock_rf._grade_states(recording, clock, *observations, states)
    source_frames = dict.fromkeys(SOURCES, 0)
    source_frames["unavailable"] = len(fold) - result["predicted_frames"]
    for row, detail in zip(result["per_fold"], details, strict=True):
        row.update(detail)
        if row["source"] != "unavailable":
            source_frames[row["source"]] += row["held_frames"]
        elif row["status"] == "no_symmetric_fit":
            row["status"] = "no_eligible_trajectory"
    return result | dict(
        schema=SCHEMA,
        method=METHOD,
        algorithm_name=ALGORITHM,
        candidate_order=list(alternate.FAMILIES),
        source_frames=source_frames,
    )
