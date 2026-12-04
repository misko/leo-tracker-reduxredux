"""Conditional first-record placement from recurring ID and coordinate signs within one clock."""

import numpy as np
from scipy.special import softmax

from tools.rooftop_burst_replay import field_soft, layout_evidence

LENGTHS = np.asarray(layout_evidence.LENGTHS)
D24 = int(np.flatnonzero(LENGTHS == 24)[0])
ARMS = layout_evidence.ARMS
SOURCES = (0, 1, 0, 0, 0, 2, 3)
SHIFTS = (0, 0, -2, 2, 0, 0, 0)
CUTOFF = 0.99
MIN_FRAMES = 24
SIGNATURE = np.concatenate(
    (
        field_soft.RECORD_OFFSETS["id"],
        field_soft.RECORD_OFFSETS["x"][44:64],
        field_soft.RECORD_OFFSETS["y"][44:64],
    )
)


def bounded_resources(four):
    """Quantize the real projection and relative strength. Zero represents an abstention."""
    grids = np.asarray(four)
    if grids.shape != (4, len(layout_evidence.DATA)):
        raise ValueError("expected four physical data-resource grids")
    mag = abs(grids)
    valid = np.isfinite(mag) & (mag > 0)
    out = np.zeros(grids.shape, dtype=np.int8)
    for i in range(len(grids)):
        ok = valid[i]
        if ok.any():
            strength = mag[i, ok]
            scale = max(float(np.median(strength)), 1e-15)
            signed = grids[i, ok].real / np.maximum(strength, 1e-15)
            out[i, ok] = np.rint(120 * signed * np.minimum(1, strength / scale))
    return out


def geometry(offsets):
    """Resources and polarity in first-Code-5 data-resource order for every legal length."""
    payload = 8 * LENGTHS[:, None] + np.asarray(offsets)
    factor = 2 * field_soft.PN[(21465 + (payload ^ 7)) % len(field_soft.PN)].astype(int) - 1
    return field_soft.BASE + payload, factor


def _fit(values, weights):
    w = weights[..., None]
    evidence = (w * values).sum(axis=(0, 1))
    weight = 8 + (w * abs(values)).sum(axis=(0, 1))
    return np.clip(evidence / weight, -0.90, 0.90)


def _scores(values, marks, signs):
    score = marks + np.log1p(values * signs).sum(axis=-1)
    return np.column_stack((score, np.zeros(len(score))))  # null model is a fair RF sign


def rank(resources, folds, *, parity=0):
    """Return winning length (zero for null) and uncalibrated model weight per slot and arm."""
    z = np.asarray(resources)
    folds = np.asarray(folds)
    if z.ndim != 3 or z.shape[1:] != (4, len(layout_evidence.DATA)) or z.dtype != np.int8:
        raise ValueError("expected signed int8 bounded resources for four placements per frame")
    if folds.shape != (len(z),) or not np.isin(folds, np.arange(4)).all():
        raise ValueError("expected one random four-fold assignment per frame")
    if parity not in (0, 1) or (len(z) and np.max(np.abs(z.astype(np.int16))) > 120):
        raise ValueError("invalid carrier parity or bounded resource")
    offsets = SIGNATURE[parity == (field_soft.BASE + SIGNATURE) % 2]
    mark = layout_evidence.MARKERS
    mark = mark[(field_soft.BASE + mark) % 2 == parity]
    sites, pol = geometry(offsets)
    msites, mpol = geometry(mark)
    known = 1 - 2 * layout_evidence.KNOWN[mark].astype(float)
    values, marks = [], []
    for arm, (src, shift) in enumerate(zip(SOURCES, SHIFTS, strict=True)):
        raw = z[:, src].astype(float) / (-120 if arm == 4 else 120)
        values.append(raw[:, sites + shift] * pol)
        marks.append(np.log1p(0.65 * raw[:, msites + shift] * mpol * known).sum(axis=-1))
    choices = np.zeros((len(z), len(ARMS)), dtype=np.int16)
    weights = np.zeros(choices.shape)
    labels = np.r_[LENGTHS, 0]
    for fold in np.unique(folds):
        held = folds == fold
        if held.all():
            continue
        train, marker = values[0][~held], marks[0][~held]
        membership = np.zeros(train.shape[:2])
        membership[:, D24] = 1.0
        signs = _fit(train, membership)
        for _ in range(4):
            membership = softmax(_scores(train, marker, signs), axis=1)[:, :-1]
            signs = _fit(train, membership)
        for arm in range(len(ARMS)):
            probability = softmax(_scores(values[arm][held], marks[arm][held], signs), axis=1)
            choices[held, arm] = labels[probability.argmax(axis=1)]
            weights[held, arm] = probability.max(axis=1)
    return choices, weights


def _mask(bits):
    return hex(int.from_bytes(np.packbits(bits, bitorder="little").tobytes(), "little"))


def read_fields(target, length, parity=0):
    """Keep every directly observed bit sign and flag cells on the unused physical parity."""
    which = int(np.flatnonzero(length == LENGTHS)[0])
    result = {}
    for field, offsets in field_soft.RECORD_OFFSETS.items():
        site, factor = geometry(offsets)
        values = target[site[which]].astype(int) * factor[which]
        seen = values != 0
        result[field] = dict(
            observed=_mask(seen),
            ones=_mask(values < 0),
            held=_mask(seen & (site[which] % 2 != parity)),
        )
    return result


def assess(resources, slots, folds):
    """Publish alternate-layout measurements separately from verified words and nominal D24."""
    slots, folds = np.asarray(slots), np.asarray(folds)
    if slots.ndim != 1 or len(slots) != len(resources) or folds.shape != slots.shape:
        raise ValueError("slots, resources and folds must correspond")
    if np.any(np.diff(slots) <= 0):
        raise ValueError("strict slot numbers must be unique and sorted")
    out = dict(
        status="insufficient_frames",
        tested=len(slots),
        nominees=0,
        emitted=0,
        matched_both_parities=0,
        vetoed=0,
        controls={arm: 0 for arm in ARMS[1:]},
        lengths={},
        frames=[],
    )
    if len(slots) < MIN_FRAMES or len(np.unique(folds)) != 4:
        return out
    choice, weight = rank(resources, folds)
    alternate = (choice > 0) & (choice != 24) & (weight >= CUTOFF)
    out.update(
        status="analyzed",
        nominees=int(alternate[:, 0].sum()),
        controls={
            arm: int(n) for arm, n in zip(ARMS[1:], alternate[:, 1:].sum(axis=0), strict=True)
        },
    )
    veto = alternate[:, 0] & alternate[:, 1:].any(axis=1)
    out["vetoed"] = int(veto.sum())
    accepted = np.flatnonzero(alternate[:, 0] & ~veto)
    if not len(accepted):
        return out
    # This is a second diagnostic on the previously unexamined carriers. It cannot
    # change which rows the primary selector exported or their conditional bit masks.
    odd_choice, odd_weight = rank(resources, folds, parity=1)
    for index in accepted:
        length = int(choice[index, 0])
        same = bool(odd_choice[index, 0] == length and odd_weight[index, 0] >= CUTOFF)
        out["matched_both_parities"] += int(same)
        out["lengths"][str(length)] = out["lengths"].get(str(length), 0) + 1
        target = resources[index, 0]
        out["frames"].append(
            dict(
                slot=int(slots[index]),
                fold=int(folds[index]),
                directory_bytes=length,
                model_weight=float(weight[index, 0]),
                other_carrier_parity=dict(
                    length=int(odd_choice[index, 0]),
                    weight=float(odd_weight[index, 0]),
                    same_at_cutoff=same,
                ),
                placements={
                    arm: dict(length=int(label), weight=float(w))
                    for arm, label, w in zip(ARMS, choice[index], weight[index], strict=True)
                },
                proposed=read_fields(target, length),
                fixed_24=read_fields(target, 24),
            )
        )
    out["emitted"] = len(out["frames"])
    return out
