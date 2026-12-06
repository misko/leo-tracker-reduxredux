import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

root = Path(__file__).resolve().parent
summary = json.loads((root / "summary.json").read_bytes())
colours = ["#1c526b", "#838487", "#ba542f"]
labels = ["FULLSAMP07 · whole clip", "Frozen early estimate", "Forward weight updates"]
fig, axes = plt.subplots(1, 2, figsize=(10.6, 4.2), layout="constrained")
axes[0].set(xlabel="Training frames assimilated since initialization",
            ylabel="Agreement with qualified held signs (%)",
            title="Held-frame bit agreement")
groups = summary["training_updates"]
for colour, label, col in zip(colours, labels, range(3), strict=True):
    axes[0].plot(range(len(groups)), [x["percent"][col] for x in groups.values()],
                 marker="o", lw=2, color=colour, label=label)
axes[0].set_xticks(range(len(groups)), ["0–15","16–63","64–255","256+"], fontsize=9)
axes[0].legend(fontsize=8, loc="center right")
axes[1].set(xlabel="3D velocity discrepancy from causal TLE (m/s)",
            ylabel="Fraction of clips at or below discrepancy (%)",
            title="Velocity against the frozen candidate orbit")
errors=[]
for path in (root / "outputs").glob("*.npz"):
    with np.load(path) as data:
        if len(data["errors"]):
            errors.append(np.median(data["errors"],axis=0)[1])
for colour, label, values in zip(colours, labels, np.sort(np.array(errors),axis=0).T, strict=True):
    axes[1].step(values, np.arange(1,len(values)+1)*100/len(values),
                 label=label, color=colour, lw=1.8, where="post")
axes[1].set_xscale("log")
for ax in axes:
    ax.grid(alpha=.18)
    ax.spines[["top","right"]].set_visible(False)
fig.suptitle(f'Inside one second · {summary["contributing_clips"]} clips and {summary["frames"]:,} held frames', weight="bold")
fig.savefig(root / "forward-filter.png", dpi=180)
