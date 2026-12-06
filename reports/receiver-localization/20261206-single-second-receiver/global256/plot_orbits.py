"""Show the actual 256 simulated geometries and their one-second signatures."""
import sys
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
import numpy as np

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from plot import ATLAS,coast_segments


def main():
    with np.load(HERE/"orbits.npz") as z,np.load(ATLAS) as atlas:
        fig,axes=plt.subplots(1,2,figsize=(11.8,4.1),layout="constrained",
                             gridspec_kw=dict(width_ratios=(1.26,1)))
        ax,sc=axes
        coast=coast_segments(atlas,lambda x:x,(-180,180,-90,90))
        ax.add_collection(LineCollection(coast,linewidths=.45,colors="#7c878a"))
        speed=z["true_range_rate_mps"]/1000.
        scatter=ax.scatter(z["true_site_lon_deg"],z["true_site_lat_deg"],s=19,c=speed,
                           cmap="coolwarm",vmin=-7.2,vmax=7.2,edgecolors="white",linewidths=.2)
        ax.set(xlim=(-180,180),ylim=(-90,90),aspect="equal",xlabel="Longitude (°)",ylabel="Latitude (°)",
               title="Where the simulated receivers were placed")
        cb=fig.colorbar(scatter,ax=ax,location="bottom",shrink=.67,aspect=40,pad=.025)
        cb.set_label("True range rate (km/s) · positive is receding")
        sc.scatter(z["elevation_deg"],z["true_range_accel_mps2"],s=21,c=speed,cmap="coolwarm",
                   vmin=-7.2,vmax=7.2,alpha=.77,edgecolors="none")
        sc.set(xlabel="Satellite elevation at the true receiver (°)",
               ylabel="Change in range rate (m/s²)",title="One second of orbital motion",
               xlim=(-2,90),ylim=(-3,110))
        sc.grid(alpha=.16)
        fig.suptitle("256 independent receiver sites with 254 visible Starlink spacecraft",weight="bold")
        fig.savefig(HERE/"forward-geometries.png",dpi=150)


if __name__=="__main__": main()
