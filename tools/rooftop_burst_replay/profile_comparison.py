"""Compare three blind views of the same science interval using physical sample counters."""

import json
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict

import matplotlib.pyplot as plt
import numpy as np

VIEWS = ("full", "first_half", "second_half")
SCHEMA = "leo.rooftop-window-comparison/v1"
EIGHTHS_PER_SAMPLE = 8


def pair_starts(full, halves):
    """Return original indices of unique mutual matches and the ambiguous counts on both sides."""
    left = sorted(enumerate(full), key=lambda item: item[1])
    right = sorted(enumerate(halves), key=lambda item: item[1])
    counters = [counter for _, counter in right]
    candidates = []
    counterparts = Counter()
    for _, counter in left:
        lo = bisect_left(counters, counter - EIGHTHS_PER_SAMPLE)
        hi = bisect_right(counters, counter + EIGHTHS_PER_SAMPLE)
        neighbors = [index for index, _ in right[lo:hi]]
        candidates.append(neighbors)
        counterparts.update(neighbors)
    pairs = []
    ambiguous_left = 0
    for (index, _), neighbors in zip(left, candidates, strict=True):
        if len(neighbors) == 1 and counterparts[neighbors[0]] == 1:
            pairs.append((index, neighbors[0]))
        elif neighbors:
            ambiguous_left += 1
    return pairs, ambiguous_left, len(counterparts) - len(pairs)


def _field_indices(groups):
    full, early, late = groups
    union = early | late
    return dict(
        full=sorted(full),
        first_half=sorted(early),
        second_half=sorted(late),
        half_union=sorted(union),
        shared=sorted(full & union),
        full_only=sorted(full - union),
        halves_only=sorted(union - full),
    )


def _z_signs(stage, view, clock):
    if clock is None:
        return {}
    path = stage / view / clock["z"]["artifact"]
    supported = json.loads(path.read_bytes())["constant_sign_candidates"]
    zero, one = (set(supported[k]) for k in ("zero_indices", "one_indices"))
    if zero & one or len(zero | one) != clock["z"]["constant_sign_candidates"]:
        raise ValueError("inconsistent conditional Z signs")
    return dict.fromkeys(zero, 0) | dict.fromkeys(one, 1)


def _fields(stage, clocks):
    result = {}
    for axis in "XY":
        rows = [clock["motion"]["axes"].get(axis, {}) if clock else {} for clock in clocks]
        result[axis] = {
            key: _field_indices([set(r.get(key + "_indices", [])) for r in rows])
            for key in ("supported", "changing")
        }
    signs = [_z_signs(stage, name, c) for name, c in zip(VIEWS, clocks, strict=True)]
    full, early, late = signs
    result["Z"] = dict(
        conditional_constant_signs=_field_indices([set(s) for s in signs]),
        opposite_to_full=sorted(
            i for i in full if any(i in h and h[i] != full[i] for h in (early, late))
        ),
        opposite_between_halves=sorted(i for i in early.keys() & late if early[i] != late[i]),
    )
    return result


def compare_views(views, stage):
    """Link clocks only when matched frames have a unique counterpart and consistent IDs."""
    clocks = {name: {c["clock"]: c for c in views[name]["clocks"]} for name in VIEWS}
    starts = {
        name: [
            (n, name, t)
            for n, c in clocks[name].items()
            for t in c["accepted_eighth_sample_counters"]
        ]
        for name in VIEWS
    }
    full = starts["full"]
    halves = starts["first_half"] + starts["second_half"]
    pairs, af, ah = pair_starts([r[2] for r in full], [r[2] for r in halves])
    frames = {name: len(starts[name]) for name in VIEWS}
    frames.update(
        shared=len(pairs),
        ambiguous_full=af,
        ambiguous_halves=ah,
        full_only=None if af else len(full) - len(pairs),
        halves_only=None if ah else len(halves) - len(pairs),
        distinct=None if af or ah else len(full) + len(halves) - len(pairs),
    )
    edges = defaultdict(Counter)
    for i, j in pairs:
        number, name, _ = halves[j]
        edges[name, number][full[i][0]] += 1
    # Reject ambiguous clock assignments, even if one link had more shared starts.
    links = defaultdict(list)
    for (name, child), parents in edges.items():
        if len(parents) == 1:
            (parent,) = parents
            links[parent, name].append(child)
    rows = []
    used = set()
    for number, parent in clocks["full"].items():
        attached = {}
        for name in VIEWS[1:]:
            half_clocks = links[number, name]
            competing = any(
                number in parents and len(parents) > 1
                for (view, _), parents in edges.items()
                if view == name
            )
            if len(half_clocks) == 1 and not competing:
                (child,) = half_clocks
                attached[name] = clocks[name][child]
        linked_ids = {c["identity"]["id_word"] for c in [parent, *attached.values()]}
        linked_ids.discard(None)
        conflict = len(linked_ids) > 1
        if conflict:
            attached = {}
        for name, child in attached.items():
            used.add((name, child["clock"]))
        rows.append(
            dict(
                clock=number,
                linked_half_clocks={k: c["clock"] for k, c in attached.items()},
                shared_starts={k: edges[k, c["clock"]][number] for k, c in attached.items()},
                id_conflict=conflict,
                fields=_fields(stage, [parent, *(attached.get(name) for name in VIEWS[1:])]),
            )
        )
    ids = {name: views[name]["confirmed_ids"] for name in VIEWS}
    ids["half_union"] = sorted(set(ids["first_half"]) | set(ids["second_half"]))
    return dict(
        schema=SCHEMA,
        algorithm_name=views["full"]["algorithm_name"],
        matching_tolerance_native_samples=1,
        frames=frames,
        ids=ids,
        clocks=rows,
        unmatched_half_clocks=[
            dict(view=name, clock=n, candidate_full_clocks=sorted(edges[name, n]))
            for name in VIEWS[1:]
            for n in clocks[name]
            if (name, n) not in used
        ],
    )


def render(path, comparison):
    """Show frame counts in all views and conditional bit support by associated clock."""
    frames, ids, rows = (comparison[k] for k in ("frames", "ids", "clocks"))
    fields = ("X", "Y", "Z")
    fig, (top, bottom) = plt.subplots(
        2, figsize=(7.5, 4.4 + 0.34 * len(rows)), layout="constrained"
    )
    try:
        labels = ["Full 400 ms", "First 200 ms", "Last 200 ms"]
        values = [frames[k] for k in VIEWS]
        bars = top.barh(labels, values, color=["#176c73", "#5a749c", "#859abb"])
        top.bar_label(
            bars,
            labels=[
                f"{n}   ID {', '.join(map(str, ids[k]))}" if ids[k] else str(n)
                for k, n in zip(VIEWS, values, strict=True)
            ],
            padding=4,
        )
        top.set_xlim(0, max(1, max(values)) * 1.55)
        top.invert_yaxis()
        top.set_xlabel("Accepted frame starts")
        top.set_title(f"{comparison['algorithm_name']} · 400 ms and independent 200 ms halves")
        if rows:
            ticks = [f"Clock {c['clock']} · {field}" for c in rows for field in fields]
            pos = np.arange(len(ticks))
            for offset, source, title, color in (
                (-0.18, "full", "Full 400 ms", "#176c73"),
                (0.18, "half_union", "Either linked half", "#5a749c"),
            ):
                counts = [
                    len(
                        c["fields"][field][
                            "conditional_constant_signs" if field == "Z" else "supported"
                        ][source]
                    )
                    for c in rows
                    for field in fields
                ]
                bars = bottom.barh(pos + offset, counts, height=0.32, color=color, label=title)
                bottom.bar_label(bars, padding=3)
            bottom.set_yticks(pos, ticks)
            bottom.invert_yaxis()
            bottom.set_xlim(0, max(1, bottom.get_xlim()[1]) * 1.13)
            bottom.set_xlabel("Supported bit positions (Z uses conditional constant signs)")
            bottom.legend(loc="upper center", bbox_to_anchor=(0.5, -0.3), ncol=2, frameon=False)
        else:
            bottom.set_axis_off()
            bottom.text(
                0.5,
                0.5,
                "No full-window clock for a paired bit comparison",
                ha="center",
                va="center",
                transform=bottom.transAxes,
            )
        fig.savefig(path, dpi=116)
    finally:
        plt.close(fig)
