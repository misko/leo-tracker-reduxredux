"""Report binary modulation measurements for matched, uncontaminated OFDM apertures."""

from collections import Counter

import numpy as np

ARMS = ("target", "displaced_342us", "displaced_620us")


def summarize(layout_rows, measured):
    rows = []
    reasons = Counter()
    counts = dict(target=0, wrong_pn=0, displaced_342us=0, displaced_620us=0)
    for row in layout_rows:
        slot = row["slot"]
        sample = measured.get(slot)
        if row["status"] == "clock_overlap":
            status = "clock_overlap"
        elif sample is None:
            status = "not_measured"
        else:
            status = sample["status"]
            arms = sample["arms"]
            if status == "measured" and any(arms.get(k, {}).get("candidate") is None for k in ARMS):
                status = "incomplete_controls"
        info = dict(slot=slot, tier=row["tier"], sample_index=row["sample_index"], status=status)
        if sample is not None and status != "clock_overlap":
            info["arms"] = sample["arms"]
        if status == "measured":
            for k in ARMS:
                counts[k] += int(arms[k]["candidate"])
            counts["wrong_pn"] += int(arms["target"]["wrong_pn_candidate"])
        rows.append(info)
        reasons[status] += 1
    summary = dict(
        symbol=3,
        tested=reasons["measured"],
        positive=counts,
        status_counts=dict(reasons),
    )
    return summary, rows


def render(path, rows, rate, clock):
    from matplotlib import pyplot as plt

    measured = [r for r in rows if r["status"] == "measured"]
    if not measured:
        return False
    time = np.asarray([r["sample_index"] for r in measured]) * 1e3 / rate
    fig, axes = plt.subplots(2, 1, sharex=True, figsize=(9, 5), layout="constrained")
    try:
        for ax, curves in zip(
            axes,
            (
                (
                    ("target", "score", "Expected tones", "#156b65"),
                    ("target", "wrong_pn_score", "Wrong phase sequence", "#888787"),
                ),
                (
                    ("displaced_342us", "score", "342 µs displacement", "#486685"),
                    ("displaced_620us", "score", "620 µs displacement", "#aa592b"),
                ),
            ),
            strict=True,
        ):
            for arm, field, label, color in curves:
                values = [r["arms"][arm][field] for r in measured]
                ax.scatter(time, values, s=12, alpha=0.7, color=color, label=label)
            ax.axhline(0, color="#555555", ls="--", lw=0.8)
            ax.set_ylabel("Log likelihood score\nper tone")
            ax.legend(loc="upper right", ncols=2, fontsize=8)
            ax.grid(axis="y", alpha=0.2)
        axes[0].set_title(f"Clock {clock} · binary modulation on OFDM symbol 3")
        axes[-1].set_xlabel("Time since recording start (ms)")
        fig.savefig(path, dpi=130)
    finally:
        plt.close(fig)
    return True
