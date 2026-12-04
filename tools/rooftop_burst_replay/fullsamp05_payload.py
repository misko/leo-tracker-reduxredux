"""Re-corroborate frozen FULLSAMP05 forecasts at marker-witnessed record addresses."""

from collections import defaultdict

import numpy as np

from . import fullsamp04_confidence as confidence
from . import fullsamp05_windows as windows
from .offset_witness import ALTERNATES

AXES = "XYZ"
BITS = np.arange(64)
PARITY = tuple(sum(1 << b for b in range(p, 64, 2)) for p in (0, 1))
ALL = (1 << 64) - 1


def words(bits):
    raw = np.ascontiguousarray(np.packbits(bits, axis=-1, bitorder="little"))
    return raw.view("<u8")[..., 0]


def hexword(value):
    return f"{int(value):016x}"


def signed_words(values):
    return words(values != 0), words(values < 0)


def join(mask, one, extra, value):
    return mask | extra, one | (value & extra & ~mask)


def _indices(slots, subset):
    indices = np.searchsorted(slots, subset)
    if np.any(indices >= len(slots)) or not np.array_equal(slots[indices], subset):
        raise ValueError("Model slots do not match the measured aperture roster")
    return indices


def _nominal(pregate, slots, z04):
    """Keep physical, periodic and timing-extension votes separately before the held RF check."""
    components = {}
    native = _indices(slots, np.asarray(pregate.get("native_slot", []), int))
    expanded = _indices(slots, np.asarray(pregate.get("expanded_slot", []), int))
    shape = (len(slots), 3, 64)
    for ai, axis in enumerate("XY"):
        for method in ("trajectory", "independent", "adjacent", "expanded"):
            if method not in components:
                components[method] = np.zeros(shape, dtype=np.int8)
            dest = components[method]
            if method == "trajectory" and axis in pregate.get("trajectory", {}):
                dest[native, ai] = pregate["trajectory"][axis]
            elif method == "expanded" and "expanded_signs" in pregate:
                dest[expanded, ai] = pregate["expanded_signs"][ai]
            elif method in ("independent", "adjacent"):
                for bit, signs in pregate.get("periodic", {}).get((axis, method), {}).items():
                    dest[native, ai, bit] = signs
    z = np.zeros(64, np.int8)
    for key, sign in (("zero_indices", 1), ("one_indices", -1)):
        sites = z04["constant_sign_candidates"][key]
        if z[sites].any():
            raise ValueError("Conflicting nominal Z forecast")
        z[sites] = sign
    components["constant_z"] = np.zeros(shape, dtype=np.int8)
    components["constant_z"][:, 2] = z
    positive = np.logical_or.reduce([v > 0 for v in components.values()])
    negative = np.logical_or.reduce([v < 0 for v in components.values()])
    folds = {}
    for key, indices in (
        ("native", native),
        ("expanded", expanded),
        ("z", _indices(slots, np.asarray(pregate.get("z_slot", []), int))),
    ):
        labels = pregate.get(key + "_folds")
        if labels is not None:
            if np.shape(labels) != (3, len(indices)):
                raise ValueError("Invalid native random-fold roster")
            folds[key] = dict(zip(indices.tolist(), np.asarray(labels).T.tolist(), strict=True))
    return components, positive, negative, folds


def _read(positive, negative, target):
    zero = positive & (target > 0).all(axis=-3)
    one = negative & (target < 0).all(axis=-3)
    return words(zero | one), words(one)


def _expanded(pregate, slot, target, positive, negative):
    """Re-evaluate the opposite-axis held pilot quality with the new address and frozen training."""
    cal = pregate.get("expanded_calibration")
    if cal is None or slot not in pregate["new_slot"]:
        return positive, negative
    rows = _indices(pregate["expanded_slot"], [slot])
    q = confidence.disjoint_quality(
        cal["states"],
        cal["base_times"],
        cal["base_folds"],
        cal["base_joint"],
        cal["centered"][rows],
        cal["folds"][:, rows],
        target[None, 0, :2],
    )[:, 0]
    positive, negative = positive.copy(), negative.copy()
    for a in range(2):
        # The stored eligibility already requires all random fits to agree.
        allowed = cal["eligible"][a, rows[0]] & cal["rule"][a, 4 + q[a], BITS]
        pred = pregate["expanded_vote"][a, rows[0]]
        positive[a], negative[a] = allowed & (pred > 0), allowed & (pred < 0)
    return positive, negative


def _witnesses(slots, counters, folds, address):
    selected = defaultdict(list)
    visited = set()
    for frame in address["frames"]:
        slot = frame["slot"]
        i = int(_indices(slots, [slot])[0])
        if frame["counter8"] != int(counters[i]) or frame["fold"] != int(folds[i]) or i in visited:
            raise ValueError("Address witness and receiver frame identity differ")
        visited.add(i)
        parities = set()
        for bank in frame["banks"]:
            if not bank["witnessed"]:
                continue
            p, d = bank["held_parity"], bank["directory_bytes"]
            if p not in (0, 1) or d not in ALTERNATES or p in parities:
                raise ValueError("Invalid or duplicated witnessed carrier bank")
            parities.add(p)
            selected[d].append((i, p))
    return selected


def _candidate_counts():
    return dict(added=0, shadow_added=0, conflicts=0, shadow_conflicts=0, lost_if_replaced=0)


def _placement_comparison(
    raw, positive, negative, window_masks, window_ones, baseline, values, parity, axis, require_xy
):
    """Apply the target-trained permit to every arm. Each arm has its own upper-window decision."""
    placed = []
    clean = np.isfinite(raw).all((0, 1))
    held = PARITY[parity]
    for p in range(4):
        model, model_one = _read(positive, negative, raw[:, p])
        m = int(model[axis]) & int(words(clean[axis]))
        if axis < 2 and require_xy and not clean[:2].all():
            m = 0
        o = int(model_one[axis]) & m
        m, o = join(m, o, int(window_masks[p, axis]), int(window_ones[p, axis]))
        placed.append(
            dict(
                mask=hexword(m),
                ones=hexword(o),
                blank_on_held_bank=hexword(m & ~baseline & held),
                opposite_on_held_bank=hexword(m & baseline & (o ^ values) & held),
            )
        )
    return placed


def score(
    pregate,
    slots,
    counters8,
    soft,
    time,
    folds,
    core,
    base_mask,
    base_ones,
    z04,
    address,
    alternates,
    *,
    all_base_mask=None,
):
    """Audit both addresses with nominal training. A candidate may add only on its held bank."""
    from .fullsamp05 import upper_words

    slots, counters8, folds = map(np.asarray, (slots, counters8, folds))
    n = len(slots)
    if (
        soft.shape != (n, 2, 4, 192)
        or base_mask.shape != (n, 3)
        or base_ones.shape != (n, 3)
        or any(np.shape(v) != (n,) for v in (time, counters8, folds))
        or np.any(np.diff(slots) <= 0)
        or len(np.unique(counters8)) != n
    ):
        raise ValueError("Expected one signed word per axis and a unique ordered physical roster")
    components, pos, neg, fit_folds = _nominal(pregate, slots, z04)
    raw = soft.reshape(n, 2, 4, 3, 64)
    reconstructed = _read(pos, neg, raw[:, :, 0])
    if not (
        np.array_equal(base_mask, reconstructed[0]) and np.array_equal(base_ones, reconstructed[1])
    ):
        raise ValueError("D24 pre-corroboration audit differs from the released signed words")
    cm, co = upper_words(core)
    baseline, values = join(base_mask, base_ones, cm[:, 0], co[:, 0])
    accepted_base = base_mask if all_base_mask is None else np.asarray(all_base_mask)
    seen = np.bitwise_or.reduce(accepted_base, axis=0, initial=np.uint64(0))
    seen |= np.bitwise_or.reduce(baseline, axis=0, initial=np.uint64(0))
    counts = {}
    for a, axis in enumerate(AXES):
        total = sum(int(v).bit_count() for v in accepted_base[:, a])
        total += sum(int(v).bit_count() for v in baseline[:, a] & ~base_mask[:, a])
        counts[axis] = dict(baseline=total, **_candidate_counts())
    frames = [
        dict(
            slot=int(slot),
            counter8=int(counters8[i]),
            fold=int(folds[i]),
            model_folds={k: v[i] for k, v in fit_folds.items() if i in v},
            candidates=[],
        )
        for i, slot in enumerate(slots)
    ]
    permits = {k: signed_words(v) for k, v in components.items()}
    for i, frame in enumerate(frames):
        frame["pre_rf"] = {}
        frame["nominal"] = {
            axis: [hexword(baseline[i, a]), hexword(values[i, a])] for a, axis in enumerate(AXES)
        }
        for key, (masks, ones) in permits.items():
            if masks[i].any():
                frame["pre_rf"][key] = {
                    axis: [hexword(masks[i, a]), hexword(ones[i, a])]
                    for a, axis in enumerate(AXES)
                    if masks[i, a]
                }
    selected = _witnesses(slots, counters8, folds, address)
    choices = defaultdict(set)
    for directory, candidates in selected.items():
        for index, _ in candidates:
            choices[index].add(directory)
    ambiguous = {i for i, choices_at_slot in choices.items() if len(choices_at_slot) > 1}
    directory_counts = {}
    fill_slots = set()
    fold_add = np.zeros((4, 3), np.uint64)
    for d, matches in selected.items():
        scoped = soft.copy()
        guards = {}
        for i, _ in matches:
            alt, guard = alternates[int(slots[i]), d]
            if np.shape(alt) != (2, 4, 192) or np.shape(guard) != (192,):
                raise ValueError("Invalid shifted coordinate measurements")
            guards[i] = np.asarray(guard, bool).reshape(3, 64)
            scoped[i] = np.where(np.asarray(guard)[None, None], alt, np.nan)
        shifted_core, _ = windows.proposals(soft, time, folds, held_soft=scoped)
        sm, so = upper_words(shifted_core)
        by_axis = directory_counts[str(d)] = {a: _candidate_counts() for a in AXES}
        for i, parity in matches:
            alternate = scoped[i].reshape(2, 4, 3, 64)
            target = alternate[:, 0]
            clean = np.isfinite(alternate).all((0, 1))
            full = clean.all(axis=1)
            both_xy = bool(full[:2].all())
            pp, nn = pos[i], neg[i]
            if both_xy:
                pp, nn = _expanded(pregate, int(slots[i]), target, pp, nn)
            mask, one = _read(pp, nn, target)
            mask &= words(clean)
            one &= mask
            strict = mask.copy()
            strict[:2] &= np.uint64(ALL if both_xy else 0)
            shadow = strict.copy()
            if full[0]:
                shadow[0] = mask[0]
            strict, ones = join(strict, one & strict, sm[i, 0], so[i, 0])
            shadow, shadow_ones = join(shadow, one & shadow, sm[i, 0], so[i, 0])
            detail = dict(
                held_parity=parity,
                directory_bytes=d,
                complete_xy=both_xy,
                conflicting_addresses=i in ambiguous,
                axes={},
            )
            for a, axis in enumerate(AXES):
                b, v = int(baseline[i, a]), int(values[i, a])
                m, o, sh, sho = map(int, (strict[a], ones[a], shadow[a], shadow_ones[a]))
                held = PARITY[parity]
                proposal, shadow_proposal = m & ~b & held, sh & ~b & held
                publishable = axis != "Z" and i not in ambiguous
                add, shadow_add = (proposal, shadow_proposal) if publishable else (0, 0)
                loss = b & ~m & held
                conflict, shadow_conflict = b & m & (v ^ o) & held, b & sh & (v ^ sho) & held
                metrics = dict(
                    added=add,
                    shadow_added=shadow_add,
                    lost_if_replaced=loss,
                    conflicts=conflict,
                    shadow_conflicts=shadow_conflict,
                )
                for key, word in metrics.items():
                    counts[axis][key] += word.bit_count()
                    by_axis[axis][key] += word.bit_count()
                if add:
                    fill_slots.add(int(slots[i]))
                    fold_add[folds[i], a] |= np.uint64(add)
                detail["axes"][axis] = {
                    name: hexword(word)
                    for name, word in dict(
                        guard=words(guards[i][a]),
                        clean=words(clean[a]),
                        baseline_mask=b,
                        baseline_ones=v,
                        shifted_mask=m,
                        shifted_ones=o,
                        hypothetical_added_mask=proposal,
                        hypothetical_shadow_added_mask=shadow_proposal,
                        added_mask=add,
                        added_ones=o & add,
                        lost_if_replaced_mask=loss,
                        opposite_mask=conflict,
                        shadow_added_mask=shadow_add,
                        shadow_added_ones=sho & shadow_add,
                        shadow_opposite_mask=shadow_conflict,
                        permitted_zero=words(pp[a]),
                        permitted_one=words(nn[a]),
                    ).items()
                }
                for key, wm, wo in (("nominal", cm, co), ("alternate", sm, so)):
                    detail["axes"][axis][key + "_window_by_placement"] = [
                        [hexword(wm[i, p, a]), hexword(wo[i, p, a])] for p in range(4)
                    ]
                for key, measured, positive, negative, wm, wo in (
                    ("nominal", raw[i], pos[i], neg[i], cm[i], co[i]),
                    ("alternate", alternate, pp, nn, sm[i], so[i]),
                ):
                    detail["axes"][axis][key + "_by_placement"] = _placement_comparison(
                        measured,
                        positive,
                        negative,
                        wm,
                        wo,
                        b,
                        v,
                        parity,
                        a,
                        require_xy=True,
                    )
            if full[0] and not full[1]:
                x_axis = detail["axes"]["X"]
                comparison = _placement_comparison(
                    alternate,
                    pp,
                    nn,
                    sm[i],
                    so[i],
                    int(baseline[i, 0]),
                    int(values[i, 0]),
                    parity,
                    axis=0,
                    require_xy=False,
                )
                for combined, regular in zip(
                    comparison, x_axis["alternate_by_placement"], strict=True
                ):
                    combined["extra_blank_on_held_bank"] = hexword(
                        int(combined["blank_on_held_bank"], 16)
                        & ~int(regular["blank_on_held_bank"], 16)
                    )
                x_axis["shadow_by_placement"] = comparison
            frames[i]["candidates"].append(detail)
    for a, axis in enumerate(AXES):
        bits = ((fold_add[:, a, None] >> BITS.astype(np.uint64)) & 1).sum(axis=0)
        counts[axis]["new_clock_sites"] = (int(words(bits > 0)) & ~int(seen[a])).bit_count()
        counts[axis]["added_repeated_folds_sites"] = int((bits >= 2).sum())
    return dict(
        bit_order="LSB 0 to MSB 63; each signed pair contains mask, one-bits",
        pre_rf_components=["trajectory", "independent", "adjacent", "expanded", "constant_z"],
        placement_names=["target", "following_symbol", "displaced_342us", "displaced_620us"],
        placement_test="Frozen target-trained permitted signs, fixed target opposite-axis quality "
        "and address for every placement. Each placement uses both held readers and its own "
        "held upper-window signs. Blank and opposite comparisons use the released D24 target.",
        strict_xy_gate="all 128 XY sites clean on both readers and four placements for motion",
        shadow_xy_gate="X may use all 64 clean X sites with partial Y and nominal opposite-axis "
        "quality. Y retains the complete XY gate.",
        nominal_identity_frames=n,
        conflicting_address_slots=sorted(int(slots[i]) for i in ambiguous),
        counts=counts,
        by_directory=directory_counts,
        frames=frames,
        fill_slots=sorted(fill_slots),
    )
