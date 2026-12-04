"""Separate source and aperture diagnostics for measured FULLSAMP05 clock tracks."""

from collections import Counter

import numpy as np

from . import channel_reference, field_soft, frame_prefix, fullsamp05_windows, sync
from .payload import fields, wide


def accepted(track):
    return [s["target"] for s in track["slots"] if s.get("target") and s["target"]["accepted"]]


def layout(source, tracks):
    arc = wide.source_aperture(source, reference_edges=fields.MEASURED_EDGES)
    guard = wide.wide.EDGE_GUARD_HZ + wide.wide.SPACING / 2
    lo, hi = arc.bounds
    cfo = np.asarray([e["cfo_hz"] for tr in tracks for e in accepted(tr)])
    rows = {}
    for directory in (24, 40):
        rows[str(directory)] = {}
        for field, offsets in field_soft.RECORD_OFFSETS.items():
            bins = fields.DATA[field_soft.BASE + 8 * directory + offsets]
            rows[str(directory)][field.upper()] = dict(
                zero_offset_in_band=arc.covered(bins, 0).tolist(),
                frames_in_band=arc.covered(bins[None], cfo[:, None]).sum(0, dtype=int).tolist(),
            )
    return dict(
        frames=len(cfo),
        actual_if_hz=int(source["center_hz"]),
        rf_bandwidth_hz=int(arc.bandwidth),
        guarded_if_hz=[
            float(arc.capture_center + arc.shift + lo + guard),
            float(arc.capture_center + arc.shift + hi - guard),
        ],
        passband_model=arc.provenance,
        received_cfo_range_hz=[float(cfo.min()), float(cfo.max())] if len(cfo) else [],
        bit_order="LSB first",
        layouts=rows,
        status="geometry_only",
    )


def peer_geometry(source, tracks):
    measured = [np.asarray([e["sample_index"] for e in accepted(tr)]) for tr in tracks]
    rate, fft, slot = source["sample_rate_hz"], frame_prefix.FFT, frame_prefix.SLOT
    xyz_start = int(channel_reference.T[1, 0])
    starts = np.linspace(0, rate, 51)
    occupancy = np.array([np.histogram(t, starts)[0] for t in measured], dtype=int).reshape(-1, 50)
    lengths = channel_reference.sync_templates(channel_reference.SSS, 0, 1)[0].size
    counts = Counter()
    for own, t in enumerate(measured):
        for other, p in enumerate(measured):
            if other == own:
                continue
            # Measured known-preamble support [p, p+2*SLOT) only, with half-open FFT edges.
            for field, offset, width in (
                ("reference", channel_reference.TRIM, lengths),
                ("reference", int(channel_reference.T[0, 0]), fft),
                ("target", xyz_start, fft),
                ("following", xyz_start + slot, fft),
            ):
                left, right = t + offset, t + offset + width
                first = np.searchsorted(p, left - 2 * slot, side="right")
                end = np.searchsorted(p, right, side="left")
                for index in np.flatnonzero(end > first):
                    for ix in range(first[index], end[index]):
                        overlap = min(right[index], p[ix] + 2 * slot) - max(left[index], p[ix])
                        counts[(own + 1, other + 1, field, float(t[index]), float(p[ix]))] += float(
                            overlap
                        )
    rows = [
        dict(
            clock=clock,
            peer_clock=peer,
            field=field,
            start_sample=t,
            peer_start_sample=p,
            overlap_samples=overlap,
        )
        for (clock, peer, field, t, p), overlap in counts.items()
    ]
    return dict(
        status="measured_geometry" if len(tracks) >= 2 else "requires_two_measured_clocks",
        clocks=len(tracks),
        frames=sum(map(len, measured)),
        bin_ms=20,
        fft_samples=fft,
        sample_rate_hz=int(rate),
        occupancy_by_clock=occupancy.tolist(),
        shared_bins=int(((occupancy > 0).sum(0) >= 2).sum()),
        max_concurrent_clocks=int((occupancy > 0).sum(0).max()),
        target_frames_touched=len(
            {(r["clock"], r["start_sample"]) for r in rows if r["field"] == "target"}
        ),
        intersections=rows,
        cancellation_applied=False,
    )


def _poly(x, y, degree, floor):
    keep = np.ones(len(x), dtype=bool)
    for _ in range(3):
        coef = np.polynomial.polynomial.polyfit(x[keep], y[keep], degree)
        residual = y - np.polynomial.polynomial.polyval(x, coef)
        centered = residual[keep] - np.median(residual[keep])
        sigma = max(floor, 1.4826 * np.median(abs(centered)))
        inlier = abs(residual) <= 4 * sigma
        if inlier.sum() < max(5, degree + 2) or np.array_equal(inlier, keep):
            break
        keep = inlier
    return coef, sigma


def _fit(rows):
    if len(rows) < 7 or np.ptp(rows[:, 1]) < sync.RATE * 0.024:
        return None
    slot, start, cfo = rows[:, :3].T
    origin = np.median(slot)
    mid = np.median(start - (slot - origin) * sync.TICK)
    period = np.polyfit(slot - origin, start - mid, 1)[0]
    if abs(period - sync.TICK) > 5:
        return None
    x = (slot - origin) / 750
    delay, ts = _poly(x, start - mid - (slot - origin) * period, 2 if len(slot) >= 24 else 1, 0.75)
    frequency, fs = _poly(x, cfo, 1, 10_000)
    return origin, mid, period, delay, ts, frequency, fs


def _nominate(models, start, cfo, tracks):
    ranked = []
    for clock, (origin, mid, period, delay, ts, frequency, fs) in enumerate(models, 1):
        tick = round((start - mid) / period + origin)
        x = (tick - origin) / 750
        dt = start - mid - (tick - origin) * period - np.polynomial.polynomial.polyval(x, delay)
        df = cfo - np.polynomial.polynomial.polyval(x, frequency)
        if abs(dt) <= 12 and abs(df) <= 50_000:
            score = (dt / ts) ** 2 + (df / fs) ** 2 + 2 * np.log(ts * fs / 10_000)
            ranked.append((score, clock, tick))
    ranked.sort()
    if not ranked or (len(ranked) > 1 and ranked[1][0] < ranked[0][0] + 2 * np.log(10)):
        return None
    _, clock, slot = ranked[0]
    if not 0 <= slot < len(tracks[clock - 1]["slots"]):
        return None
    target = tracks[clock - 1]["slots"][slot]["target"]
    return None if target and target["accepted"] else (clock, slot)


def assignment(recording, tracks, direct):
    """Test unoccupied slots with independent blind seeds; control candidates get identical fits."""
    known = np.array([e["sample_index"] for tr in tracks for e in accepted(tr)])
    eligible = {}
    series = []
    folds = fullsamp05_windows.receiver_folds(recording, np.arange(1000) * 480_000)

    def fold_at(s):
        ms = round(float(s) * 8) // 480_000
        if not 0 <= ms < 1000:
            raise ValueError("Source candidate is outside the one-second science interval")
        return int(folds[ms])

    for tr in tracks:
        members = []
        for row in tr["slots"]:
            seed, tgt = row.get("seed"), row.get("target")
            if seed:
                start = seed["sample_index"]
                canonical = tgt["sample_index"] if tgt and tgt["accepted"] else start
                members.append((row["slot"], start, seed["cfo_hz"], fold_at(canonical)))
        series.append(np.array(members, dtype=float).reshape(-1, 4))
    for arm in ("target", "wrong_lag"):
        seeds = direct.get(arm, [])
        eligible[arm] = {
            e["sample_index"]: e for e in seeds if not np.any(abs(known - e["sample_index"]) <= 12)
        }
    status = "requires_two_measured_clocks" if len(tracks) < 2 else "scored"
    rows = []
    fitted = 0
    if len(tracks) >= 2:
        for fold in range(4):
            models = [_fit(s[s[:, 3] != fold]) for s in series]
            if any(m is None for m in models):
                continue
            fitted += 1
            for arm, events in eligible.items():
                for start, e in events.items():
                    if fold_at(start) == fold:
                        hit = _nominate(models, start, e["cfo_hz"], tracks)
                        if hit:
                            rows.append(
                                dict(
                                    arm=arm,
                                    fold=fold,
                                    start_sample=float(start),
                                    cfo_hz=float(e["cfo_hz"]),
                                    clock=hit[0],
                                    slot=hit[1],
                                )
                            )
        if not fitted:
            status = "insufficient_training_seeds"
    # Ambiguous duplicate nominations cannot identify a distinct new physical start.
    multiplicity = Counter((r["arm"], r["clock"], r["slot"]) for r in rows)
    for r in rows:
        r["unique_slot"] = multiplicity[r["arm"], r["clock"], r["slot"]] == 1
    return dict(
        status=status,
        clocks=len(tracks),
        fitted_folds=fitted,
        accepted_starts=len(known),
        blind={arm: len(direct.get(arm, [])) for arm in eligible},
        unused={arm: len(d) for arm, d in eligible.items()},
        nominated={
            arm: sum(r["arm"] == arm and r["unique_slot"] for r in rows) for arm in eligible
        },
        nominations=rows,
        identity_confirmed=False,
        frames_added_to_primary=0,
    )
