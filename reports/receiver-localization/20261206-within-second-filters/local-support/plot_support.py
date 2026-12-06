import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

root = Path(__file__).resolve().parent
by_width = json.loads((root/"support.json").read_text())["all"]
width = np.array(sorted(map(int, by_width)))
rows = [by_width[str(w)] for w in width]
x = np.arange(len(rows))
fig, ax = plt.subplots(figsize=(8.0,4.4))
fig.subplots_adjust(left=.10, right=.97, bottom=.17, top=.77)
fig.suptitle("Can one rooftop recording support repeated local fits?", y=.98, weight="bold", fontsize=15)
fig.text(.5,.87,"672 archived one-second recordings  ·  disjoint windows on the same received clock",
         ha="center",fontsize=10)
for label, key, shift, color in [
        ("At least two windows", "scans_two", -.18, "#157674"),
        ("Every window in the second", "scans_all", .18, "#9ca7b3")]:
    counts = [r[key] for r in rows]
    ax.bar(x+shift, counts, .34, label=label, color=color)
    for pos,n in zip(x+shift,counts,strict=True):
        ax.annotate(str(n), (pos,n), (0,3), textcoords="offset points", ha="center", fontsize=9)
ax.set(xticks=x,xticklabels=[f"{n} ms" for n in width], ylabel="Recordings meeting the frame-count criterion",
       ylim=(0,672),xlabel="Local window duration")
ax.grid(axis="y",alpha=.15)
ax.spines[["top","right"]].set_visible(False)
ax.legend(frameon=False,loc="upper left",fontsize=9)
fig.savefig(root/"local-fit-opportunities.png",dpi=150)
