"""Read partial first-record signs, retaining independent complex phase for every epoch."""

import narrow_directory as nd
import numpy as np
import pooled_id as pool
import ten_msps as ten
from scipy import fft, ndimage, signal

TONES = np.arange(-86, -56)
RECORD = nd.DATA[420:446]
PN = 1 - 2 * nd.pn15()[(21465 + ((192 + np.arange(26)) ^ 7)) % 32767].astype(int)


def extract(raw, epochs, cfos, sss, center, rate, width, *, null=False):
    up = ten.RATE // rate
    before = round(4e-6 * rate)
    samples = np.arange(-before, round(24e-6 * rate))
    offsets = np.arange(-5, 6)
    grid = np.arange(-75000, 75001, 25000)
    refs = [r[::4] for r in nd.sync_templates(sss, center, width)]
    n = np.arange(len(refs[0]))
    tap = signal.firwin(48 * up + 1, width / 2, fs=ten.RATE, window=("kaiser", 8.6))
    radius = int(width / (2 * nd.SPACING)) + 3
    bins = np.arange(center - radius, center + radius + 1)
    rot_data = nd.resource_phase(bins, nd.pn15())
    relevant = (bins >= TONES[0]) & (bins <= TONES[-1])
    rng = np.random.default_rng(20261126)
    result = [[], [], []]
    for low in range(0, len(epochs), 128):
        t = epochs[low : low + 128] * rate / 1e7
        indices = np.rint(t).astype(int)
        v = raw[indices[:, None] + samples]
        v = v[:, :, 0].astype("float32") + 1j * v[:, :, 1].astype("float32")
        if null:
            v = fft.ifft(fft.fft(v, axis=1) * np.exp(2j * np.pi * rng.random(v.shape)), axis=1)
        iq = signal.resample_poly(v, up, 1, axis=1, window=tap.astype("float32"))
        roi = np.rint((t - indices + before) * up).astype(int)
        freq = cfos[low : low + len(t), None] + grid
        rot = np.exp(-2j * np.pi * freq[:, :, None] * n / ten.RATE).astype("complex64")
        ids = np.arange(len(t))
        scores = []
        for slot, ref in enumerate(refs):
            ix = roi[:, None, None] + ten.TRIM + slot * ten.SLOT + offsets[None, :, None] + n
            v = iq[ids[:, None, None], ix]
            scores.append(
                abs((v * ref.conj()) @ rot.swapaxes(1, 2))
                / np.maximum(np.linalg.norm(v, axis=2)[:, :, None] * np.linalg.norm(ref), 1e-20)
            )
        off, cf = np.unravel_index(
            (scores[0] + scores[1]).reshape(len(t), -1).argmax(axis=1), (len(offsets), len(grid))
        )
        f = freq[ids, cf]
        result[2].append(np.minimum(scores[0][ids, off, cf], scores[1][ids, off, cf]))
        iq_rot = np.exp(-2j * np.pi * f[:, None] * np.arange(64) / ten.RATE)
        in_band = abs((bins - center) * nd.SPACING + f[:, None]) <= width / 2 - 100000
        spectra = []
        for slot in (1, 2, 3):
            start = roi + offsets[off] + slot * ten.SLOT + 2
            z = fft.fft(iq[ids[:, None], start[:, None] + np.arange(64)] * iq_rot, axis=1)
            spectra.append(z[:, (bins - center) % 64])
        channel = ndimage.gaussian_filter1d(
            spectra[0] / sss[bins % 1024], 1.4, axis=1, mode="nearest"
        )
        for slot, field in enumerate(spectra[1:]):
            z = np.where(in_band, field * channel.conj() / rot_data, 0)
            z /= np.maximum(np.linalg.norm(z, axis=1, keepdims=True), 1e-20)
            tones = np.zeros((len(t), len(TONES)), dtype="complex64")
            tones[:, bins[relevant] - TONES[0]] = z[:, relevant]
            result[slot].append(tones)
    return tuple(np.concatenate(blocks) for blocks in result)


def observations(raw, t, f, sss, center, rate, width, origin):
    correct, slot, q = extract(raw, t, f, sss, center, rate, width)
    off, _, _ = extract(raw, t + 3200, f, sss, center, rate, width)
    null, _, _ = extract(raw, t, f, sss, center, rate, width, null=True)
    return dict(
        time=t / 1e7 + origin,
        center=np.full(len(t), center),
        correct=correct,
        wrong_slot=slot,
        wrong_time=off,
        phase_null=null,
        quality=q,
    )


def connected_signs(seen):
    vis = seen.astype("int32")
    edges = vis.T @ vis >= 8
    reached = np.zeros(seen.shape[1], bool)
    reached[pool.TRAIN] = vis[:, pool.TRAIN].sum(axis=0) >= 8
    allowed = np.ones(seen.shape[1], bool)
    allowed[pool.HELD] = False
    for _ in range(seen.shape[1]):
        extra = edges[reached].any(axis=0) & allowed
        if not (extra & ~reached).any():
            break
        reached |= extra
    return reached


def score_fit(z, q, half, weight):
    observed = abs(z) > 0
    weights = np.maximum(q - 0.30, 0) ** 2 if weight else np.ones(len(q))
    fits = []
    for test in (False, True):
        keep = (half == test) & (weights > 0)
        if keep.sum() < 8:
            return None
        v, w, seen = z[keep], weights[keep], observed[keep]
        connected = connected_signs(seen)
        id_mask = int(np.dot(connected[11:].astype(int), 1 << np.arange(15)))
        if not id_mask:
            return None
        signs = pool.signs_book()
        take = np.r_[pool.TRAIN, np.arange(11, 26)]
        trial = v[:, take] * connected[take]
        gram = (trial.conj().T @ (w[:, None] * trial)).real.astype("float32")
        book = np.flatnonzero((np.arange(32768) & ~id_mask) == 0)
        likelihood = np.einsum("ij,ij->i", signs[book] @ gram, signs[book])
        best = int(likelihood.argmax())
        alt = float(np.partition(likelihood, -2)[-2])
        unique = bool(likelihood[best] > alt + max(1e-6, abs(alt) * 1e-7))
        number = int(book[best])
        phase = trial @ signs[number]
        good = abs(phase) > 1e-9
        aligned = (v * (phase.conj() / np.maximum(abs(phase), 1e-20))[:, None]).real
        held_means = (
            np.sum(w[:, None] * aligned[:, pool.HELD], axis=0) * pool.MARKER_SIGNS[pool.HELD]
        )
        held_seen = np.sum(seen[:, pool.HELD] & good[:, None], axis=0) >= 8
        fits.append(
            dict(
                mask=id_mask,
                value=number,
                unique=unique,
                epochs=int(keep.sum()),
                held_seen=int(np.dot(held_seen.astype(int), 1 << np.arange(4))),
                held_pass=int(
                    np.dot((held_seen & (held_means > 0)).astype(int), 1 << np.arange(4))
                ),
            )
        )
    return fits


def replicate(fits):
    if any(part is None for part in fits):
        return None
    rows = [r for pair in fits for r in pair]
    masks = {r["mask"] for r in rows}
    values = {r["value"] for r in rows}
    held = int(np.bitwise_and.reduce([r["held_seen"] for r in rows]))
    if (
        len(masks) != 1
        or len(values) != 1
        or held.bit_count() < 2
        or not all(r["unique"] and r["held_seen"] == r["held_pass"] for r in rows)
    ):
        return None
    return dict(mask=masks.pop(), value=values.pop(), held_common=held)


def evaluate_lower(segments, midpoint):
    result = dict(
        status="abstain",
        number_low15=None,
        id_mask=None,
        fragment_value=None,
        detail="Insufficient repeated in-band signs, held markers or control separation.",
    )
    if not segments:
        return result, {}
    data = {key: np.concatenate([s[key] for s in segments]) for key in segments[0]}
    half = data["time"] >= midpoint
    tests = {}
    checks = [
        ("correct", "correct", 0),
        *((f"shift_{i:+d}", "correct", i) for i in (-2, -1, 1, 2)),
        *((key, key, 0) for key in ("wrong_slot", "wrong_time", "phase_null")),
    ]
    for name, key, shift in checks:
        z = data[key][:, np.searchsorted(TONES, RECORD + shift)] * PN
        fits = [score_fit(z, data["quality"], half, w) for w in (False, True)]
        tests[name] = dict(fits=fits, repeated=replicate(fits))
    primary = tests["correct"]["repeated"]
    competitors = [
        name for name, v in tests.items() if name != "correct" and v["repeated"] is not None
    ]
    if primary is not None and not competitors:
        mask = primary["mask"]
        if mask != 32767:
            result.update(
                status="fragment",
                id_mask=mask,
                fragment_value=primary["value"],
                detail="Repeated polarity-anchored subset of the L=24 first-record number.",
            )
        elif primary["held_common"] == 15:
            result["detail"] = (
                "A full repeated L=24 pattern is present under a common-emitter assumption. "
                "Cross-tuning emitter continuity is unverified."
            )
    return result, dict(
        hypotheses=tests,
        qualified_controls=competitors,
        centers_by_half=[np.unique(data["center"][half == h]).tolist() for h in (False, True)],
        directory_crc_observed=False,
    )
