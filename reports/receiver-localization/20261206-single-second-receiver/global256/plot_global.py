"""Draw the synthetic single-satellite, single-second localization results."""
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter
import numpy as np

BASE = Path(__file__).resolve().parent
ATLAS = BASE.parents[3] / "tools/rooftop_burst_replay/ground-track-geography.npz"
METHODS = {
    "horizon": ("Horizon", "#6a737a", "--"),
    "rate": ("Midpoint rate", "#24569e", "-"),
    "slope": ("Rate change", "#c17020", "-"),
    "both": ("Rate and change", "#087d70", "-"),
    "added-drift": ("Both + 50 m/s² drift", "#925383", ":"),
}


def data():
    with (BASE/"maps-0.25.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    with np.load(BASE/"orbits.npz") as z:
        cases, latitude, longitude = (z[k] for k in ("case","true_site_lat_deg","true_site_lon_deg"))
        elevation = z["elevation_deg"]
    selected = {k:sorted((r for r in rows if r["method"]==k),key=lambda r:int(r["case"])) for k in METHODS}
    for records in selected.values():
        np.testing.assert_array_equal([int(r["case"]) for r in records],cases)
        np.testing.assert_allclose([float(r["elevation_deg"]) for r in records],elevation)
    areas = {k:np.array([float(r["area90_km2"]) for r in records])/1e6 for k,records in selected.items()}
    inside = np.array([bool(int(r["covers90"])) for r in selected["both"]])
    assert len(cases)==256 and len({r["error_donor"] for r in selected["both"]})==66
    assert all(np.isfinite(v).all() and (v>0).all() for v in areas.values())
    return latitude,longitude,elevation,areas,inside


def world_map(ax,lat,lon,areas,inside):
    with np.load(ATLAS) as z:
        land=z["world"][::-1,::3][::3]==1
    xx=np.deg2rad(np.arange(-180+.125,180,.75))
    yy=np.deg2rad(np.arange(-90+.125,90,.75))
    ax.set_facecolor("#eaf1f3")
    ax.contourf(xx,yy,land,levels=[.5,1.5],colors=["#ece7dc"],zorder=0)
    ax.contour(xx,yy,land,levels=[.5],colors="#809297",linewidths=.45,zorder=1)
    norm=LogNorm(vmin=areas.min(),vmax=areas.max())
    dots=ax.scatter(np.deg2rad(lon),np.deg2rad(lat),s=20,c=areas,norm=norm,cmap="viridis_r",
                    edgecolors="#243e46",linewidths=.35,alpha=.96,zorder=4)
    ax.grid(lw=.4,alpha=.5,color="#87989e")
    ax.set_xticks(np.deg2rad([-120,-60,0,60,120]))
    ax.set_yticks(np.deg2rad([-60,-30,0,30,60]))
    ax.tick_params(axis="both",labelsize=8,colors="#4e6066")
    ax.spines["geo"].set_color("#7a8e94")
    ax.set_title("Each dot is a simulated receiver. Colour shows its 90% area using rate and rate change.",
                 fontsize=10,pad=15)
    return dots


def area_cdf(ax,areas):
    for key,(label,color,ls) in METHODS.items():
        v=np.sort(areas[key])
        ax.step(v,np.arange(1,len(v)+1)/len(v)*100,where="post",color=color,ls=ls,
                linewidth=2.4 if key=="both" else 1.6,label=label)
    ax.set_xscale("log")
    ax.xaxis.set_major_formatter(FuncFormatter(lambda v,_:f"{v:g}"))
    ax.set(ylabel="Simulated cases at or below area (%)",ylim=(-1,102),xlabel="90% area (million km² · log scale)")
    ax.set_title("Area by measurement",loc="left",weight="bold",fontsize=12)
    ax.axhline(50,lw=.7,ls=":",c="#8b9a9c",zorder=0)
    ax.grid(alpha=.17)


def elevation_plot(ax,elevation,area,inside):
    ax.scatter(elevation[inside],area[inside],s=15,color="#147e76",alpha=.45,
               edgecolor="none",label="True site inside 90% region")
    ax.scatter(elevation[~inside],area[~inside],s=28,marker="x",color="#ae501d",
               linewidths=.9,label="True site outside")
    # Keep the small high-elevation sample visible rather than summarizing it as a stable bin.
    for low,high in [(0,10),(10,30),(30,60)]:
        v=area[(elevation>=low)&(elevation<high)]
        if len(v):
            ax.hlines(np.median(v),low,high,color="#26343d",lw=1.9)
    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v,_:f"{v:g}"))
    ax.set(xlabel="True satellite elevation (degrees)",ylabel="90% area (million km² · log scale)",
           xlim=(-2,max(80,elevation.max()+1)))
    ax.set_title("Joint estimate by simulated elevation",loc="left",weight="bold",fontsize=12)
    handles,labels=ax.get_legend_handles_labels()
    handles.append(Line2D([],[],color="#26343d",lw=1.8))
    ax.legend(handles,labels+["Median within elevation band"],frameon=False,fontsize=8.2,
              loc="upper right")
    ax.grid(alpha=.17)


def main():
    lat,lon,elevation,areas,inside=data()
    fig=plt.figure(figsize=(11.6,9.6))
    layout=fig.add_gridspec(2,2,left=.09,right=.98,bottom=.115,top=.887,height_ratios=[1.19,1],
                            wspace=.32,hspace=.36)
    outer=layout[0,:].subgridspec(1,4,width_ratios=[.17,1,.045,.17],wspace=.11)
    world=fig.add_subplot(outer[0,1],projection="mollweide")
    dots=world_map(world,lat,lon,areas["both"],inside)
    cbax=fig.add_subplot(outer[0,2])
    box=cbax.get_position()
    cbax.set_position([box.x0,box.y0+box.height*.14,box.width*.62,box.height*.72])
    cb=fig.colorbar(dots,cax=cbax)
    cb.set_label("90% area (million km² · log scale)",fontsize=9)
    cb.ax.tick_params(labelsize=8)
    left,right=(fig.add_subplot(layout[1,i]) for i in range(2))
    area_cdf(left,areas);elevation_plot(right,elevation,areas["both"],inside)
    handles,labels=left.get_legend_handles_labels()
    fig.legend(handles,labels,loc="center",bbox_to_anchor=(.50,.474),ncol=len(handles),
               frameon=False,fontsize=9.2,columnspacing=1.8)
    for ax in (left,right):
        ax.spines[["right","top"]].set_visible(False)
        ax.tick_params(labelsize=9)
    fig.suptitle("What one second from one satellite can localize in simulation",fontsize=17,weight="bold",y=.975)
    fig.text(.5,.936,"256 stationary sites sampled uniformly by Earth surface area  ·  One visible satellite per site",
             ha="center",fontsize=10.5)
    footer=(f"The joint 90% region contained {inside.sum()} of {len(inside)} generated sites. "
            "Truth coordinates and elevations were used for simulation and evaluation only.")
    fig.text(.09,.056,footer,fontsize=9)
    fig.text(.09,.031,"Timing errors were sampled in pairs from 66 held-out spacecraft observed at one rooftop. "
             "The geographic map uses Natural Earth.",fontsize=8.7,color="#42555b")
    fig.savefig(BASE/"global-results.png",dpi=165,bbox_inches="tight",pad_inches=.17)
    plt.close(fig)


if __name__=="__main__":
    main()
