"""Blind short-dwell low-15 RF word estimation and independent-visit validation."""

from collections import defaultdict, deque
from functools import lru_cache

import numpy as np
from scipy.ndimage import median_filter

from leo.scanner.adaptid01 import observed, training_word
from leo.scanner.adaptive_id_evidence import load_reader

RATE = 10_000_000
WIDTH = 8_000_000
LENGTH = 200_000
PERIOD = RATE / 750
COARSE_CFOS = (-250_000, 0, 250_000)
MATCH_WINDOW = 30 * RATE
MIN_STARTS = 4
SPLIT_SEED = 202612062043
CONTROLS = {
    "word": ("wrong", "ctrl_minus2", "ctrl_plus2", "ctrl_time"),
    "wrong": ("word", "wrong_minus2", "wrong_plus2", "wrong_time"),
}


@lru_cache(maxsize=1)
def templates():
    reader, sss = load_reader()
    refs = reader.nd.sync_templates(sss, -71, WIDTH)
    native = [r[:: reader.nd.RATE // RATE] for r in refs]
    banks = [
        [
            np.ascontiguousarray(
                t * np.exp(2j * np.pi * f * np.arange(len(t)) / RATE) / np.linalg.norm(t),
                dtype=np.complex64,
            )
            for t in native
        ]
        for f in COARSE_CFOS
    ]
    return banks, [r[::4] for r in refs]


def best_unthresholded(raw):
    """Keep a noise baseline by scoring even a window with no measured preambles."""
    reader, _ = load_reader()
    banks, fine = templates()
    data = raw[:, 0].astype("float32") + 1j * raw[:, 1].astype("float32")
    n = len(banks[0][0])
    power = np.r_[0.0, np.cumsum(abs(data) ** 2, dtype=np.float64)]
    inverse = 1 / np.sqrt(np.maximum(power[n:] - power[:-n], 1e-20))
    slot = round(4.4e-6 * RATE)
    # Keep the refinement and the furthest wrong-time window inside this visit.
    low, high = 130, len(data) - 3480
    peaks = []
    for bank, hz in zip(banks, COARSE_CFOS, strict=True):
        first, second = [abs(np.correlate(data, r, "valid")) for r in bank]
        joint = first[:-slot] * inverse[:-slot] + second[slot:] * inverse[slot:]
        index = low + int(np.argmax(joint[low:high]))
        peaks.append((float(joint[index]), index, hz))
    _, index, hz = max(peaks, key=lambda item: item[0])
    left = index - round(6.2e-6 * RATE)
    size = round(25.6e-6 * RATE)
    win = reader.nd.convert(data[left : left + size], RATE, 0, WIDTH)[::4]
    pos, cfo, _ = reader.dwell_id.refine(win, 90, hz, fine)
    start = left + pos * RATE / reader.ten.RATE
    if start <= 100 or start + 3450 >= LENGTH:
        raise ValueError("unthresholded preamble refinement exceeded the visit bounds")
    return np.array([start]), np.array([cfo])


def sparse_track(seeds):
    """Choose a preamble cadence without using the proposed word in the fit."""
    a = np.asarray(seeds, dtype=float)
    a = a[(a[:, 0] > 100) & (a[:, 0] + 3450 < LENGTH)]
    if not len(a):
        return None
    time, cfo, quality = a.T
    best_key = None
    for index, origin in enumerate(time):
        frame = np.rint((time - origin) / PERIOD).astype(int)
        match = (abs(time - origin - frame * PERIOD) <= 30) & (abs(cfo - cfo[index]) <= 100_000)
        selected = {}
        for j in np.flatnonzero(match):
            k = frame[j]
            if k not in selected or quality[j] > quality[selected[k]]:
                selected[k] = j
        epochs = np.asarray(sorted(selected))
        indices = np.asarray([selected[k] for k in epochs])
        key = len(epochs), np.sum(quality[indices]), np.max(quality[indices]), -index
        if best_key is None or key > best_key:
            best_key, best_selection = key, (epochs, indices)
    epochs, indices = best_selection
    span = np.arange(epochs[0], epochs[-1] + 1)
    times = np.interp(span, epochs, time[indices])
    offsets = np.interp(span, epochs, median_filter(cfo[indices], 5, mode="nearest"))
    return times, offsets, np.isin(span, epochs)


def force_word(pool, spectrum, shift=0):
    if not len(spectrum):
        return None
    observations = observed(pool, spectrum, shift)
    if not np.all(np.isfinite(observations)):
        raise ValueError("nonfinite extracted spectrum")
    return training_word(observations[:, np.r_[pool.TRAIN, 11:26]], pool.signs_book())


def score(iq):
    """Score one 20 ms receiver visit across the complete low-15 word codebook."""
    if iq.dtype != np.dtype("<i2") or iq.shape != (LENGTH, 2):
        raise ValueError("ADAPTID04 expects 200,000 complex CI16 samples from one receiver")
    reader, sss = load_reader()
    seeds = reader.acquire(iq, RATE, WIDTH, -71, 250_000, sss)
    track = None
    if len(seeds) >= 8:
        try:
            times, offsets, seen, _ = reader.pool.timing_track(seeds, len(iq))
            if len(times):
                track, mode = (times, offsets, seen), "native_track"
        except ValueError:
            pass  # Too few starts on a common cadence for the full reader.
    if track is None and len(seeds):
        track = sparse_track(seeds)
        mode = "sparse_track"
    if track is None:
        times, offsets = best_unthresholded(iq)
        track, mode = (times, offsets, np.zeros(len(times), bool)), "subthreshold_peak"
    times, offsets, seen = track
    spectrum, wrong, quality = reader.pool.extract(iq, times, offsets, sss)
    measured = int(sum(seen))
    out = dict(
        word=force_word(reader.pool, spectrum),
        wrong=force_word(reader.pool, wrong),
        proposals=len(seeds),
        measured=measured,
        slots=len(times),
        mode=mode,
        sync_quality=float(np.mean(quality)),
        measured_cfo_hz=float(np.median(np.asarray(offsets)[seen])) if measured else None,
    )
    if measured >= MIN_STARTS:
        displaced, wrong_displaced, _ = reader.pool.extract(iq, times + 3200, offsets, sss)
        out.update(
            ctrl_minus2=force_word(reader.pool, spectrum, -2),
            ctrl_plus2=force_word(reader.pool, spectrum, 2),
            ctrl_time=force_word(reader.pool, displaced),
            wrong_minus2=force_word(reader.pool, wrong, -2),
            wrong_plus2=force_word(reader.pool, wrong, 2),
            wrong_time=force_word(reader.pool, wrong_displaced),
        )
    return out


def passes_controls(a, b, field):
    """Every wrong placement must disagree with the candidate and across the two visits."""
    for control in CONTROLS[field]:
        left, right = a.get(control), b.get(control)
        if left is None or right is None or a[field] in (left, right) or left == right:
            return False
    return True


def matches(rows, field):
    """Return independent visit pairs on one channel, maximizing weakest-lane support."""
    recent = defaultdict(deque)
    pairs = {}
    for b in rows:
        if b.get("measured", 0) < MIN_STARTS or b.get(field) is None:
            continue
        key = (b["ch"], b[field])
        queue = recent[key]
        while queue and b["counter"] - queue[0]["counter"] > MATCH_WINDOW:
            queue.popleft()
        for a in queue:
            if a["visit"] == b["visit"] or not passes_controls(a, b, field):
                continue
            pair_key = (*key, a["visit"], b["visit"])
            strength = min(a["measured"], b["measured"])
            if pair_key not in pairs or strength > pairs[pair_key][0]:
                pairs[pair_key] = (strength, a, b)
        queue.append(b)
    return [(a, b) for _, a, b in pairs.values()]


def discovery_visits(rows, seed=SPLIT_SEED):
    """Assign physical visits to one partition before reading either receiver's scores."""
    rng = np.random.default_rng(seed)
    by_channel = defaultdict(set)
    for row in rows:
        by_channel[row["ch"]].add(row["visit"])
    discovery = set()
    for channel in sorted(by_channel):
        visits = sorted(by_channel[channel])
        discovery.update(map(int, rng.permutation(visits)[: 3 * len(visits) // 5]))
    return discovery


def candidate_summary(rows, field, discovery):
    pairs = matches(rows, field)
    by_word = defaultdict(list)
    for a, b in pairs:
        by_word[a["ch"], a[field]].append((a, b))
    output = []
    for (channel, word), witnesses in sorted(by_word.items()):
        visits = {r["visit"] for pair in witnesses for r in pair}
        training = [
            (a, b) for a, b in witnesses if a["visit"] in discovery and b["visit"] in discovery
        ]
        heldout_lanes = set()
        for h in rows:
            if (
                h["ch"] != channel
                or h["visit"] in discovery
                or h.get(field) != word
                or h.get("measured", 0) < MIN_STARTS
            ):
                continue
            for a, b in training:
                distance = min(abs(h["counter"] - r["counter"]) for r in (a, b))
                if distance <= MATCH_WINDOW and all(passes_controls(r, h, field) for r in (a, b)):
                    heldout_lanes.add((h["visit"], h["rx"]))
                    break
        heldout = sorted({visit for visit, _ in heldout_lanes})
        output.append(
            dict(
                ch=channel,
                word=word,
                visits=len(visits),
                discovery_visits=len({r["visit"] for pair in training for r in pair}),
                heldout_visits=len(heldout),
                heldout_visit_numbers=heldout,
                heldout_receiver_witnesses=[
                    dict(visit=v, rx=rx) for v, rx in sorted(heldout_lanes)
                ],
                witness_pairs=len(witnesses),
                first_visit=min(visits),
                last_visit=max(visits),
                peak_measured=max(r["measured"] for pair in witnesses for r in pair),
            )
        )
    return output, pairs
