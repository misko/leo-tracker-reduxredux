"""Plot next-burst RF prediction discrepancies for three ways of crossing a gap."""
import csv
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
import numpy as np

root = Path(__file__).resolve().parent
with (root/"kalman/coast.csv").open() as src:
    rows = list(csv.DictReader(src))
methods = [
    ("constant_velocity", "Constant velocity", "#757c87"),
    ("fitted_acceleration", "FULLSAMP07 midpoint acceleration", "#b46321"),
    ("gravity_j2", "Integrated orbit with gravity and Earth rotation", "#08736e"),
]
fig, axes = plt.subplots(1, 2, figsize=(10, 4.25))
fig.subplots_adjust(top=.76, bottom=.21, left=.09, right=.98, wspace=.23)
fig.suptitle("How well does the previous burst predict the next RF fit?", y=.98, weight="bold", size=16)
fig.text(.5, .865, "54 matched rooftop revisits  ·  gaps of 4.8–44 seconds  ·  forecast made before the next update",
         ha="center", size=10)
for ax, field, unit, label in zip(axes, ("position_m", "speed_mps"), ("m", "m/s"),
                                   ("3D position difference", "3D velocity difference"), strict=True):
    for key, name, color in methods:
        x = np.sort([float(r[field]) for r in rows if r["method"] == key])
        assert len(x) == 54
        y = 100*np.arange(1, len(x)+1)/len(x)
        ax.step(x, y, where="post", color=color, lw=2, label=name)
        ax.plot(np.median(x), 50, "o", color=color, ms=6, mec="white", mew=.7)
    ax.set(xscale="log", xlabel=f"{label} ({unit}, log scale)", ylim=(0,102))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda value, _: f"{value:g}"))
    ax.axhline(50, color="#8a8f95", lw=.8, ls=":", zorder=0)
    ax.grid(axis="x", alpha=.16)
    ax.spines[["top","right"]].set_visible(False)
axes[0].set_ylabel("Revisits at or below this difference (%)")
handles, labels = axes[0].get_legend_handles_labels()
fig.legend(handles, labels, loc="lower center", bbox_to_anchor=(.5,.015), ncol=3, frameon=False, fontsize=9)
fig.savefig(root/"forecast-between-bursts.png", dpi=170)
