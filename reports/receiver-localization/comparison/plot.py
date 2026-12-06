"""Plot field outcomes and simulated location errors with their own denominators."""
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import ScalarFormatter

HERE = Path(__file__).resolve().parent
DS30 = HERE.parents[1] / "ALGO08/v3/ds30-full-successor/recordings.csv"
STUDY = HERE.parent / "20261206-multisat-receiver"


def read(path):
    with path.open() as handle:
        return list(csv.DictReader(handle))


def main():
    ds30 = [r for r in read(DS30) if r["algorithm"] == "installed"]
    clips = [r for r in read(HERE/"rooftop/recordings.csv")
             if r["method"] == "top-state" and r["recording"] != "all-six-independent-clocks"]
    assert len(ds30) == 455 and len(clips) == 6
    fig, (field, sim) = plt.subplots(1, 2, figsize=(11.5, 5.0), layout="constrained")
    fig.suptitle("Receiver position error on the rooftop and in simulation", fontsize=16, weight="bold")
    for label, fieldname, color, style in [
        ("ALGO08v3, fixed c = 0", "c0_error_km", "#196486", "-"),
        ("ALGO08v3, fitted c", "fitted_c_error_km", "#ad4c25", "--"),
        ("One-second RF clips", "error_km", "#6d4e8e", "-"),
    ]:
        cohort = clips if fieldname == "error_km" else ds30
        x = np.sort([float(r[fieldname]) for r in cohort if r[fieldname]])
        y = 100 * np.arange(1, len(x)+1) / len(cohort)
        field.step(np.r_[0.02,x,20],np.r_[0,y,y[-1]],where="post",label=label,color=color,ls=style,lw=2)
    field.axvline(8.193368, color="#474e54", ls=":", label="Supplied box center")
    field.set(xscale="log", xlim=(.02,20), ylim=(0,102), xlabel="Distance from rooftop reference (km)",
              ylabel="All assigned recordings within distance (%)", title="Same roof and 25 km box")
    field.set_xticks([.03,.1,.3,1,3,10]); field.xaxis.set_major_formatter(ScalarFormatter())
    field.legend(loc="upper left", fontsize=8)

    data = read(STUDY/"box50/student/estimates.csv")
    n_values = [1,2,4,8,16]
    centers = np.array([float(r["center_error_km"]) for r in data if int(r["n"])==1])
    errors = [np.array([float(r["error_km"]) for r in data if int(r["n"])==n]) for n in n_values]
    assert all(len(x)==2048 for x in errors)
    labels = ["Center"]+[str(n) for n in n_values]
    for values, label, color in [(50,"Median","#255b74"),(90,"90th percentile","#aa5528")]:
        sim.plot(labels,[np.percentile(x,values) for x in [centers,*errors]],marker="o",color=color,label=label)
    sim.set(xlabel="Distinct satellites observed",ylabel="Distance from simulated receiver (km)",
            title="256 simulated sites and 50 km boxes",ylim=(0,32))
    sim.legend(loc="lower left")
    for ax in (field,sim):
        ax.grid(axis="y",alpha=.22)
        ax.spines[["top","right"]].set_visible(False)
    fig.savefig(HERE/"comparison.png",dpi=165)
    plt.close(fig)

if __name__=="__main__":
    main()
