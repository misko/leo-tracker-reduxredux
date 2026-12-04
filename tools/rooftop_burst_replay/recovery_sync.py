"""Clock-guided weak rows and random whole-frame blind folded acquisition at 60 MS/s."""

from pathlib import Path

import numpy as np
from scipy import signal
from scipy.ndimage import uniform_filter1d
from scipy.stats import binomtest

from leo.analysis.starlink.interior_waveform import project
from tools.rooftop_burst_replay import (
    channel_reference,
    direct_frames,
    linear_carrier,
    random_id,
    sync,
)
from tools.rooftop_burst_replay.field_soft import BASE, LAYOUT, PN
from tools.rooftop_burst_replay.payload import fields, wide

# isort: split
from marker_replay import HOLD, KNOWN, TRAIN  # noqa: E402

METHOD = "random-folded-clock-v1"
SCHEMA = "leo.rooftop-frame-recovery/v1"
TICK, RATE, LAG = sync.TICK, sync.RATE, sync.SPS
WRONG_LAG = sync.ARM_SPECS["wrong_lag"][1]
DECIMATION = 4
BLIND_BW = 12_000_000
MAX_DONORS_PER_FOLD = 8
MIN_TICKS = 48
SEARCH_FREQUENCIES = np.arange(-1_200_000, 1_200_001, 200_000)
# Native samples per nominal tick. Half-sample coarse steps are refined on the wideband IQ.
PERIOD_OFFSETS = np.arange(-5, 5.01, 0.5)
MARKER_OFFSETS = np.r_[TRAIN, HOLD]
MARKER_SITES = BASE + 8 * LAYOUT + MARKER_OFFSETS
MARKER_SIGNS = -(1 - 2 * KNOWN[MARKER_OFFSETS].astype(int)) * (
    1 - 2 * PN[(21465 + ((8 * LAYOUT + MARKER_OFFSETS) ^ 7)) % len(PN)].astype(int)
)


def weak(row):
    return bool(
        row
        and min(row["sync"]) >= sync.wide.COARSE_MIN_EACH
        and sum(row["sync"]) >= sync.wide.COARSE_MIN_SUM
    )


def expanded_track(track, revisions=()):
    """Return independent timing decisions for strict+coarse payload analysis."""
    updates = {q["slot"]: q["target"] for q in revisions if q["arm"] == "target"}
    return {
        **track,
        "slots": [
            {**s, "target": {**r, "accepted": bool(r["accepted"] or weak(r))} if r else None}
            for s in track["slots"]
            for r in [updates.get(s["slot"], s["target"])]
        ],
    }


def track_summary(track):
    rows = track["slots"]
    extra = [s["slot"] for s in rows if weak(s["target"]) and not s["target"]["accepted"]]
    return dict(
        expected=len(rows),
        tested=sum(s["target"] is not None for s in rows),
        strict=sum(bool(s["target"] and s["target"]["accepted"]) for s in rows),
        extra_weak=len(extra),
        extra_slots=extra,
        weak_inclusive_controls={
            name: sum(weak(s["controls"].get(name)) for s in rows)
            for name in sync.ARM_SPECS
            if name != "target"
        },
    )


def _widen(iq, source, track):
    """Wider matched filter at failed slots; use identical search budgets on physical controls."""
    refs = _references(source)
    delays = np.arange(-sync.UPSAMPLE, sync.UPSAMPLE + 1)
    offsets_hz = np.arange(-40_000, 40_001, 20_000)
    changes = []
    for row in track["slots"]:
        if row["predicted_sample"] is None:
            continue
        for arm, (displacement, lag) in sync.ARM_SPECS.items():
            original = row["target"] if arm == "target" else row["controls"].get(arm)
            if not original or original["accepted"]:
                continue
            # Use the same sign convention as sync.measure at either edge.
            shift = min(
                (displacement, -displacement),
                key=lambda v: abs(row["predicted_sample"] + v - original["sample_index"]),
            )
            times = round((row["predicted_sample"] + shift) * sync.UPSAMPLE) + delays
            low = times.min() // sync.UPSAMPLE + sync.TRIM - sync.HALF_WIDTH
            high = times.max() // sync.UPSAMPLE + sync.TRIM + lag + len(refs[1]) + sync.HALF_WIDTH
            if low < 0 or high > len(iq):
                continue
            frequencies = original["cfo_hz"] + offsets_hz
            frequencies = frequencies[abs(frequencies) <= sync.wide.DEFAULT_CFO_HZ]
            rot = np.exp(-2j * np.pi * np.arange(len(refs[0]))[:, None] * frequencies / RATE)
            powers = sync.powers(iq, times, lag, refs, lambda x, rotation=rot: x @ rotation)
            hit = sync.maximum(times, frequencies, powers, gate=True)
            if hit["accepted"] or (weak(hit) and not weak(original)):
                changes.append(dict(slot=row["slot"], arm=arm, target=hit))
    return changes


def _strict_clock(iq, source, track):
    result = track_summary(track)
    result["revisions"] = _widen(iq, source, track)
    result["wider_strict_additions"] = sum(
        q["arm"] == "target" and q["target"]["accepted"] for q in result["revisions"]
    )
    result["total_with_weak_and_wider"] = sum(
        bool(r["target"] and r["target"]["accepted"])
        for r in expanded_track(track, result["revisions"])["slots"]
    )
    result["wider_control_revisions"] = {
        arm: sum(q["arm"] == arm for q in result["revisions"])
        for arm in sync.ARM_SPECS
        if arm != "target"
    }
    return result


def _references(source, width=None):
    arc = sync.marker_aperture(source["center_hz"])
    refs = sync.wide.sync_templates(
        sync.wide.axis_model("X")[1], arc.center_bin, width or arc.width
    )
    return [np.asarray(v / np.linalg.norm(v), dtype=np.complex64) for v in refs]


def _donors(folds):
    rng = np.random.default_rng(linear_carrier.FOLD_SEED)
    return np.sort(
        np.concatenate(
            [
                rng.permutation(np.flatnonzero(folds == j))[:MAX_DONORS_PER_FOLD]
                for j in range(linear_carrier.FOLD_COUNT)
            ]
        )
    )


def _fold_search(iq, source, folds, *, regions=1):
    """Each raw donor row stays inside one nominal slot, including its decimation filter."""
    slots = _donors(folds)
    ticks = np.arange(len(folds))
    midpoint = ticks.mean()
    base = slots[:, None] * TICK
    traces = project(iq[base + np.arange(TICK)], RATE, RATE // DECIMATION, BLIND_BW)
    refs = [r[::DECIMATION] for r in _references(source, BLIND_BW)]
    refs = [r / np.linalg.norm(r) for r in refs]
    size = len(refs[0])
    power = np.pad(np.cumsum(abs(traces) ** 2, axis=1, dtype="float64"), ((0, 0), (1, 0)))
    norm = np.sqrt(np.maximum(power[:, size:] - power[:, :-size], 1e-12)).astype("float32")
    # Two independent searches (correct and deliberately wrong symbol spacing), equal budgets.
    lags = [LAG // DECIMATION, WRONG_LAG // DECIMATION]
    best = [[[None] * linear_carrier.FOLD_COUNT for _ in range(regions)] for _ in lags]
    frequencies = SEARCH_FREQUENCIES
    sample_time = np.arange(size) * DECIMATION / RATE
    halfspan = int(np.ceil(np.max(abs(slots - midpoint)) * max(abs(PERIOD_OFFSETS)) / DECIMATION))
    for frequency in frequencies:
        rotation = np.exp(-2j * np.pi * frequency * sample_time).astype("complex64")
        p, s = [
            abs(signal.oaconvolve(traces, (r.conj() * rotation)[None, ::-1], mode="valid", axes=1))
            / norm
            for r in refs
        ]
        for a, lag in enumerate(lags):
            # Search both signs of projected epoch drift without circular wrap into other slots.
            score = uniform_filter1d(np.minimum(p[:, :-lag], s[:, lag:]), 5, axis=1)
            # Only sampled donor windows contribute. Near a boundary, some hypotheses lack
            # entire symbols. Avoid ranking hypotheses based on fewer/noisier donor rows.
            if score.shape[1] <= 2 * halfspan + 2:
                continue
            for delta in PERIOD_OFFSETS:
                shifts = np.rint((slots - midpoint) * delta / DECIMATION).astype(int)
                count = score.shape[1] - 2 * halfspan
                bags = np.zeros((linear_carrier.FOLD_COUNT, count), dtype=np.float32)
                for i, shift in enumerate(shifts):
                    start = halfspan + shift
                    bags[folds[slots[i]]] += score[i, start : start + count]
                train_scores = np.stack(
                    [bags[np.arange(len(bags)) != f].sum(axis=0) for f in range(len(bags))]
                )
                for region in range(regions):
                    left = max(0, region * (TICK // DECIMATION) // regions - halfspan)
                    right = min(count, (region + 1) * (TICK // DECIMATION) // regions - halfspan)
                    phases = train_scores[:, left:right].argmax(axis=1) + left
                    for f, phase in enumerate(phases):
                        height = float(train_scores[f, phase] / sum(folds[slots] != f))
                        if best[a][region][f] is None or height > best[a][region][f][0]:
                            best[a][region][f] = (
                                height,
                                float((phase + halfspan) * DECIMATION - sync.TRIM),
                                float(delta),
                                int(frequency),
                            )
    return slots, best


def _fit_native(iq, refs, lag, training, nominal_count, coarse):
    """Refine a clock on training apertures; each tested line predicts every held slot."""
    midpoint = (nominal_count - 1) / 2
    _, phase, delta, frequency = coarse
    relative = training - midpoint
    predicted = phase + relative * delta
    phase_grid = np.arange(-12, 12.01, 0.5)
    drift_grid = np.arange(-0.375, 0.376, 0.03125)
    radius = int(np.ceil(13 + 0.375 * max(abs(relative))))
    centers = np.rint(predicted).astype(int) + sync.TRIM
    length = len(refs[0])
    use = (centers >= radius) & (centers + radius + lag + length <= TICK)
    if use.sum() < 12:
        return None
    centers, relative, predicted = centers[use], relative[use], predicted[use]
    offsets = np.arange(-radius, radius + 1)
    native = training[use] * TICK + centers
    frequencies = frequency + np.arange(-120_000, 120_001, 20_000)
    frequencies = frequencies[abs(frequencies) <= sync.wide.DEFAULT_CFO_HZ]
    rotation = np.exp(-2j * np.pi * np.arange(length)[:, None] * frequencies / RATE).astype(
        "complex64"
    )
    scores = 0
    for r, offset in zip(refs, (0, lag), strict=True):
        data = iq[native[:, None, None] + offset + offsets[None, :, None] + np.arange(length)]
        norm = np.maximum(np.linalg.norm(data, axis=-1), 1e-12)
        scores = scores + abs(data @ (r.conj()[:, None] * rotation)) / norm[:, :, None]
    i = np.arange(len(native))[None, :]
    best = None
    remainder = predicted - (centers - sync.TRIM)
    for drift in drift_grid:
        look = radius + phase_grid[:, None] + remainder + relative * drift
        lo = np.floor(look).astype(int)
        frac = (look - lo)[:, :, None]
        profile = ((1 - frac) * scores[i, lo] + frac * scores[i, lo + 1]).mean(axis=1)
        k, f = np.unravel_index(np.argmax(profile), profile.shape)
        val = float(profile[k, f])
        if best is None or val > best[0]:
            best = (val, float(phase + phase_grid[k]), float(delta + drift), int(frequencies[f]))
    if best is None:
        return None
    return _fit_fractional(iq, refs, lag, training[use], nominal_count, best)


def _fit_fractional(iq, refs, lag, training, count, initial):
    """Train on band-limited subsample scores to preserve the intersample correlation peaks."""
    _, phase, delta, cfo = initial
    mid = (count - 1) / 2
    dt = training - mid
    local = phase + dt * delta
    rounded = np.rint(local).astype(int)
    # A 1/32-sample step per frame in the first pass can leave ~1.2 samples at an endpoint.
    radius = 4
    guard = sync.HALF_WIDTH
    start = rounded + sync.TRIM - radius - guard
    length = len(refs[0])
    width = 2 * (radius + guard) + length
    ok = (start >= 0) & (start + width + lag <= TICK)
    if ok.sum() < 12:
        return initial
    base = training[ok] * TICK + start[ok]
    offsets = np.arange(2 * radius * sync.UPSAMPLE + 1)
    pos = guard * sync.UPSAMPLE + offsets[:, None] + sync.UPSAMPLE * np.arange(length)
    rot = np.exp(-2j * np.pi * np.arange(length) * cfo / RATE).astype("complex64")
    scores = 0
    for ref, offset in zip(refs, (0, lag), strict=True):
        data = signal.resample_poly(
            iq[base[:, None] + offset + np.arange(width)],
            sync.UPSAMPLE,
            1,
            axis=1,
            window=("kaiser", 8.0),
        )
        tiles = data[:, pos]
        scores = scores + abs(tiles @ (rot * ref.conj())) / np.maximum(
            np.linalg.norm(tiles, axis=-1), 1e-12
        )
    phase_offsets = np.arange(-0.625, 0.626, 0.0625)
    best = None
    for slope in np.arange(-0.03125, 0.03126, 0.001953125):
        idx = sync.UPSAMPLE * (
            radius + (local[ok] - rounded[ok]) + dt[ok] * slope + phase_offsets[:, None]
        )
        left = np.floor(idx).astype(int)
        frac = idx - left
        i = np.arange(len(base))[None, :]
        values = ((1 - frac) * scores[i, left] + frac * scores[i, left + 1]).mean(axis=1)
        j = values.argmax()
        if best is None or values[j] > best[0]:
            best = (float(values[j]), float(phase + phase_offsets[j]), float(delta + slope), cfo)
    return best


def _sample_arm(iq, refs, predicted, slot, lag, offset, cfo):
    """Match off-time controls inside the same nominal slot as their target."""
    for shift in dict.fromkeys((offset, -offset)):
        guess = predicted + shift * sync.UPSAMPLE
        low = (guess - 1) // sync.UPSAMPLE + sync.TRIM - sync.HALF_WIDTH
        high = (guess + 1) // sync.UPSAMPLE + sync.TRIM + lag + len(refs[1]) + sync.HALF_WIDTH
        if low >= slot * TICK and high <= (slot + 1) * TICK:
            return sync.measure(iq, guess, lag, refs, cfo, 0)
    return None


def _check_signs(differences, *, margin):
    d = np.asarray(differences)
    wins = int((d > 0).sum())
    pvalue = float(binomtest(wins, len(d), 0.5, alternative="greater").pvalue) if len(d) else 1.0
    mean = float(d.mean()) if len(d) else None
    return dict(
        frames=len(d),
        wins=wins,
        mean_margin=mean,
        sign_p=pvalue,
        passes=bool(len(d) >= 8 and mean > margin and pvalue < 0.025),
    )


def _timing_evidence(rows):
    valid = [
        s
        for s in rows
        if s["target"]
        and all(s["controls"].get(n) for n in ("wrong_lag", "time_342us", "time_620us"))
    ]
    metrics = {}
    for point, label in enumerate(("pss", "sss")):
        for arm in ("time_342us", "time_620us", *(("wrong_lag",) if point else ())):
            metrics[f"{label}_over_{arm}"] = _check_signs(
                [s["target"]["sync"][point] - s["controls"][arm]["sync"][point] for s in valid],
                margin=0.025,
            )
    return metrics


def _crossfit(iq, source, membership, coarse, lag):
    refs = _references(source)
    rows = [
        dict(slot=i, fold=int(f), predicted_sample=None, seed=None, target=None, controls={})
        for i, f in enumerate(membership)
    ]
    fits, tests = [], []
    midpoint = (len(rows) - 1) / 2
    for f, estimate in enumerate(coarse):
        training = np.flatnonzero(membership != f)
        fit = _fit_native(iq, refs, lag, training, len(rows), estimate) if estimate else None
        if fit is None:
            fits.append(dict(fold=f, status="insufficient_training_aperture"))
            tests.append({})
            continue
        val, phase, delta, cfo = fit
        fits.append(
            dict(
                fold=f,
                training_score=val,
                phase_at_mid_tick=phase,
                period_samples=TICK + delta,
                cfo_hz=cfo,
                status="fitted",
            )
        )
        for slot in np.flatnonzero(membership == f):
            eighth = round(sync.UPSAMPLE * (slot * TICK + phase + (slot - midpoint) * delta))
            row = rows[slot]
            row["predicted_sample"] = eighth / sync.UPSAMPLE
            for name, (offset, _) in sync.ARM_SPECS.items():
                current = (LAG if lag == WRONG_LAG else WRONG_LAG) if name == "wrong_lag" else lag
                hit = _sample_arm(iq, refs, eighth, slot, current, offset, cfo)
                if name == "target":
                    row["target"] = hit
                else:
                    row["controls"][name] = hit
        tests.append(_timing_evidence([r for r in rows if r["fold"] == f]))
    phases = [r["phase_at_mid_tick"] for r in fits if r["status"] == "fitted"]
    # Independent training folds must describe a single clock at burst midpoint.
    spread = float(np.ptp(phases)) if len(phases) == len(fits) else None
    accepted = (
        spread is not None
        and spread <= 4
        and all(t and all(v["passes"] for v in t.values()) for t in tests)
    )
    track = dict(slots=rows, folds=fits, seed_count=0)
    diag = dict(
        folds=fits,
        held_checks=tests,
        midpoint_spread_samples=spread,
        passes=bool(accepted),
        **track_summary(track),
    )
    return track, diag


def _region_tracks(iq, source, membership, regional, lag):
    # The strongest training-only option is always measured for diagnostics. Fixed phase
    # regions also let a second satellite survive changes in rank across training folds.
    primary = [max(options, key=lambda item: item[0]) for options in zip(*regional, strict=True)]
    options = [("global", primary)]
    for j, local in enumerate(regional):
        if local == primary:
            continue
        # Native fitting can move a coarse midpoint by at most 12.625 samples in each
        # direction. Coarse disagreement >30 therefore cannot reach the 4-sample gate.
        if np.ptp([item[1] for item in local]) <= 30:
            options.append((f"phase_bin_{j}", local))
    out = []
    for label, coarse in options:
        track, diag = _crossfit(iq, source, membership, coarse, lag)
        diag["region"] = label
        if diag["passes"] and any(
            d["passes"]
            and abs(d["folds"][0]["phase_at_mid_tick"] - diag["folds"][0]["phase_at_mid_tick"]) <= 4
            for _, d in out
        ):
            continue
        out.append((track, diag))
    return out


def _held_markers(reader, track):
    """Score separate, known record tones at frozen held timings and their control apertures."""
    rows = []
    measured = []
    lo, hi = channel_reference.FRACTIONAL_APERTURE
    for s in track["slots"]:
        r = s["target"]
        if not r or not s["controls"].get("time_342us") or not s["controls"].get("time_620us"):
            continue
        starts = [
            r["sample_index"],
            s["controls"]["time_342us"]["sample_index"],
            s["controls"]["time_620us"]["sample_index"],
        ]
        if any(t + lo < s["slot"] * TICK or t + hi >= (s["slot"] + 1) * TICK for t in starts):
            continue
        if any(
            reader.rails.searchsorted(int(np.floor(t + lo)))
            != reader.rails.searchsorted(int(np.ceil(t + hi)), side="right")
            for t in starts
        ):
            continue
        cfo = r["cfo_hz"]
        if not reader.arc.covered(fields.DATA, cfo)[MARKER_SITES].all():
            continue
        arms = []
        for i, t in enumerate(starts):
            prod = channel_reference.products(reader.samples, t, cfo, reader.arc)
            arms.extend(prod if i == 0 else prod[:1])
        z = np.array(arms)[:, MARKER_SITES]
        signed = z.real / np.maximum(abs(z), 1e-20) * MARKER_SIGNS
        scores = signed[:, len(TRAIN) :].mean(axis=1)
        measured.append(signed)
        rows.append(dict(slot=s["slot"], fold=s["fold"], scores=scores.tolist()))
    diag = []
    for f in range(linear_carrier.FOLD_COUNT):
        data = [r["scores"] for r in rows if r["fold"] == f]
        if data:
            values = np.array(data)
            diag.append(
                {
                    name: _check_signs(values[:, 0] - values[:, a], margin=0.025)
                    for a, name in enumerate(("following_symbol", "time_342us", "time_620us"), 1)
                }
            )
        else:
            diag.append({})
    # Pooled known-code test is independent of candidate discovery and uses all 23 marker
    # signs. Require exact held sign agreement on every carrier in every random partition.
    counts = []
    for f in range(linear_carrier.FOLD_COUNT):
        data = [v for v, r in zip(measured, rows, strict=True) if r["fold"] == f]
        counts.append(
            ((np.mean(data, axis=0) > 0).sum(axis=1).tolist()) if len(data) >= 8 else [0] * 4
        )
    pooled = np.min(counts, axis=0) == len(MARKER_OFFSETS)
    return dict(
        folds=diag,
        rows=rows,
        passes=all(bool(t) and all(v["passes"] for v in t.values()) for t in diag),
        known_positions=MARKER_OFFSETS.tolist(),
        fold_correct_known_signs=counts,
        all_known_every_fold=bool(pooled[0] and not pooled[1:].any()),
    )


def _same_clock(candidate, known):
    """Eighth-sample starts and fitted carrier distinguish coincident periodic clocks."""

    def points(t):
        return np.array(
            sorted(
                (s["target"]["sample_index"], s["target"]["cfo_hz"])
                for s in t["slots"]
                if s["target"]
            )
        )

    a, b = points(candidate), points(known)
    if len(a) < 3 or len(b) < 3:
        return False
    j = np.abs(a[:, None, 0] - b[None, :, 0]).argmin(axis=1)
    return bool(
        np.median(abs(a[:, 0] - b[j, 0])) <= 5 and np.median(abs(a[:, 1] - b[j, 1])) <= 60_000
    )


def _pooled_id(narrow, track, key, number):
    # Clock-only timings and coarse-qualified timings have the same independently
    # randomized ID reader, following-symbol/shifted-time tests and sixteenth-bit gate.
    rows = [s for s in track["slots"] if s["target"]]
    decisions = {}
    for name, selected in (("all_timed", rows), ("coarse", [s for s in rows if weak(s["target"])])):
        decisions[name] = random_id.evaluate(
            narrow,
            [s["target"]["sample_index"] for s in selected],
            [s["target"]["cfo_hz"] for s in selected],
            [s["slot"] for s in selected],
            key,
            number,
        )
    full = {v["low16"] for v in decisions.values() if v["low16"] is not None}
    short = {v["low15"] for v in decisions.values() if v["low15"] is not None}
    accepted = len(full) == 1 and len(short) == 1 and next(iter(full)) & 0x7FFF == next(iter(short))
    return dict(
        reads=decisions,
        low16=next(iter(full)) if accepted else None,
        conflicting=len(full) > 1 or len(short) > 1 or bool(full and not accepted),
    )


def analyze(iq, source, tracks, reader, *, cp=None, narrow=None, direct=None, layout_rows=None):
    """Return the evidence ledger and independently corroborated, blind-only track(s)."""
    report = dict(
        schema=SCHEMA,
        method=METHOD,
        manifest_sha256=source["manifest_sha256"],
        strict_track_count=len(tracks),
        tracks=[_strict_clock(iq, source, t) for t in tracks],
        direct=direct_frames.analyze(iq, reader, tracks, direct, layout_rows),
    )
    nslots = len(iq) // TICK
    matching = [
        ("strict_expanded", n, expanded_track(t, study["revisions"]))
        for n, (t, study) in enumerate(zip(tracks, report["tracks"], strict=True), 1)
    ]
    if nslots < MIN_TICKS:
        direct_frames.link_expanded(report["direct"], matching)
        report.update(
            status="strict_clock" if tracks else "no_clock",
            blind=dict(status="skipped", reason="short_capture"),
        )
        return report, []
    burst = Path(source["path"]).name
    membership = linear_carrier.frame_folds(nslots, burst, 1)
    donors, coarse = _fold_search(iq, source, membership, regions=4)
    targets = _region_tracks(iq, source, membership, coarse[0], LAG)
    controls = _region_tracks(iq, source, membership, coarse[1], WRONG_LAG)
    for number, (track, diag) in enumerate(targets + controls, 1):
        if diag["passes"]:
            diag["marker"] = _held_markers(reader, track)
            if narrow is None:
                narrow = wide.virtual_receiver(
                    iq, source["center_hz"], wide.mr.RATE, wide.mr.SYNC_BW
                )
            diag["id"] = _pooled_id(narrow, track, burst, number)
    wrong = next((d for _, d in controls if d["passes"]), controls[0][1])
    recognized = []
    for track, diag in targets:
        if diag["passes"]:
            diag["matches_strict_clock"] = next(
                (n for n, t in enumerate(tracks, 1) if _same_clock(track, t)), None
            )
            if diag["matches_strict_clock"]:
                continue
            diag["marker_corroborates"] = (
                diag["marker"]["passes"] or diag["marker"]["all_known_every_fold"]
            )
            corroborated = (
                diag["marker_corroborates"] or diag["id"]["low16"] is not None
            ) and not (wrong["passes"] or diag["id"]["conflicting"])
            status = "corroborated" if corroborated else "timing_only"
            recognized.append((track, diag, status))
    recognized.sort(key=lambda item: item[2] != "corroborated")
    status = recognized[0][2] if recognized else "no_clock"
    target = recognized[0][1] if recognized else targets[0][1]
    report.update(
        status=("strict_clock" if status == "no_clock" and tracks else status),
        blind=dict(
            status=status,
            cp_positive_quarters=cp["positive_quarters"] if cp else None,
            seed=linear_carrier.FOLD_SEED,
            fold_membership=membership.tolist(),
            search_slots=donors.tolist(),
            target=target,
            wrong_spacing=wrong,
            additional_target_searches=[d for _, d in targets if d is not target],
            additional_wrong_spacing_searches=[d for _, d in controls if d is not wrong],
            phase_regions=4,
            periods_tested_native=PERIOD_OFFSETS.tolist(),
            coarse_frequencies_hz=SEARCH_FREQUENCIES.tolist(),
        ),
    )
    if recognized:
        report["blind"]["slots"] = recognized[0][0]["slots"]
    report["blind"]["candidates"] = [
        dict(status=st, region=d["region"], **track) for track, d, st in recognized
    ]
    matching.extend(
        (status, i, expanded_track(track))
        for i, (track, _, status) in enumerate(recognized, len(tracks) + 1)
    )
    direct_frames.link_expanded(report["direct"], matching)
    return report, [track for track, _, st in recognized if st == "corroborated"]
