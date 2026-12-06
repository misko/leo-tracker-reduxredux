"""Render receiver-location figures after the global radio-only fits are frozen."""
import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.colors import ListedColormap, LogNorm
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter, MaxNLocator
import numpy as np

OUT = Path(__file__).resolve().parent
ATLAS = OUT.parents[2] / "tools/rooftop_burst_replay/ground-track-geography.npz"
EXAMPLE = "20261205T054107Z-02"
PANELS = {
    "horizon": "Satellite visibility alone",
    "rate": "Midpoint range rate",
    "slope": "Change in range rate",
    "both": "Midpoint rate and its change",
}
SCENARIO_LABELS = {
    **PANELS,
    "slope-sign-unknown": "Change · both timing signs",
    "both-sign-unknown": "Rate and change · both timing signs",
    "slope-clock-drift": "Change · larger drift floor",
    "both-clock-drift": "Rate and change · larger drift floor",
    "both-ephemeris-tight": "Rate and change · no extra state error",
    "both-ephemeris-wide": "Rate and change · wider state error",
}


def get_rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def time_label(name):
    t = name.split("T")[1][:6]
    return f"{t[:2]}:{t[2:4]}:{t[4:]}"


def area_label(km2):
    if km2 >= 1e5:
        return f"{km2/1e6:.2f} million km²"
    return f"{km2:,.0f} km²"


def map_window(lon, lat, density):
    mask = density > 0
    xx, yy = lon[np.any(mask, axis=0)], lat[np.any(mask, axis=1)]
    # Place the date line outside the displayed regional support.
    gap = np.diff(np.r_[xx, xx[0]+360])
    i = np.argmax(gap)
    west = xx[(i+1)%len(xx)]
    center = west + (360-gap[i])/2
    center = (center+180)%360-180
    wrap = lambda x: (x-center+180)%360 + center-180
    ww = wrap(xx)
    padx = max(1.5, .04*np.ptp(ww))
    pady = max(1.5, .04*np.ptp(yy))
    return wrap, (ww.min()-padx,ww.max()+padx,max(-89.9,yy.min()-pady),min(89.9,yy.max()+pady))


def coast_segments(data, wrap, window):
    west,east,south,north = window
    segments = []
    starts,deltas = data["starts"],data["deltas"]
    for i,bounds in enumerate(data["bounds"]):
        if bounds[1]>north or bounds[3]<south:
            continue
        ring = np.cumsum(deltas[starts[i]:starts[i+1]],axis=0) / 100000.
        ring[:,0] = wrap(ring[:,0])
        if ring[:,0].min()>east or ring[:,0].max()<west:
            continue
        for line in np.split(ring,np.flatnonzero(abs(np.diff(ring[:,0]))>180)+1):
            if len(line)>1:
                segments.append(line)
    return segments


def receiver_map(folder, table, roof_lat, roof_lon):
    rows = {r["scenario"]:r for r in table if r["recording"]==EXAMPLE}
    with np.load(folder/(EXAMPLE+".npz")) as z:
        lon,lat = z["lon"],z["lat"]
        density = {k:z[k].astype(float) for k in PANELS}
    wrap,window = map_window(lon,lat,density["horizon"])
    west,east,south,north=window
    assert east-west<180, "Use a global projection for widely separated hemispheres"
    keep_lon = np.flatnonzero((wrap(lon)>=west-1)&(wrap(lon)<=east+1))
    keep_lon = keep_lon[np.argsort(wrap(lon[keep_lon]))]
    keep_lat = np.flatnonzero((lat>=south-1)&(lat<=north+1))
    xx,yy=wrap(lon[keep_lon]),lat[keep_lat]
    with np.load(ATLAS) as atlas:
        coast = coast_segments(atlas,wrap,window)
        world = atlas["world"][::-1,:]
    max_density = 1e6 * max(np.max(v) for v in density.values())
    norm = LogNorm(vmin=max_density*1e-3,vmax=max_density,clip=True)
    fields = plt.get_cmap("YlGnBu").copy()
    fields.set_bad(alpha=0)
    fig,axes=plt.subplots(2,2,figsize=(9.6,10.2))
    fig.subplots_adjust(left=.075,right=.85,bottom=.13,top=.885,hspace=.25,wspace=.15)
    for ax,(key,title) in zip(axes.ravel(),PANELS.items(),strict=True):
        arr=density[key][np.ix_(keep_lat,keep_lon)]
        # The frozen array is per square kilometre. Colors use a common scale across panels.
        masked=np.ma.masked_less_equal(arr*1e6,0)
        for shift in (-360,0,360):
            if 180+shift >= west and -180+shift <= east:
                ax.imshow(world,extent=(-180+shift,180+shift,-90,90),origin="lower",
                          cmap=ListedColormap(["#e8eff1","#f0ece2","#e8eff1"]),vmin=0,vmax=2,
                          interpolation="nearest",aspect="auto",zorder=0)
        img=ax.pcolormesh(xx,yy,masked,cmap=fields,norm=norm,shading="nearest",rasterized=True,zorder=1)
        ax.add_collection(LineCollection(coast,colors="#4e6468",linewidths=.42,alpha=.8,zorder=2))
        if key=="horizon":
            ax.contour(xx,yy,(arr>0).astype(float),levels=[.5],colors="#263d44",
                       linestyles="dashed",linewidths=1.05,zorder=3)
        else:
            cuts=np.array([float(rows[key]["cut90"]),float(rows[key]["cut50"])])
            assert 0<cuts[0]<cuts[1]<=np.max(arr)*(1+1e-6)
            for cut,ls in zip(cuts,["solid","dotted"],strict=True):
                ax.contour(xx,yy,arr,levels=[cut],colors="#9c3018",linestyles=ls,linewidths=1.25,zorder=3)
        ax.scatter([wrap(roof_lon)],[roof_lat],marker="*",s=105,c="#f6b23c",edgecolors="#20262c",linewidths=.8,zorder=4)
        ax.set(xlim=(west,east),ylim=(south,north),aspect=1/np.cos(np.deg2rad((south+north)/2)))
        ax.set_title(title+"\n90% area  "+area_label(float(rows[key]["area90_km2"])),fontsize=11,loc="left",pad=6)
        ax.xaxis.set_major_locator(MaxNLocator(4)); ax.yaxis.set_major_locator(MaxNLocator(5))
        ax.xaxis.set_major_formatter(FuncFormatter(lambda x,_: f"{abs((x+180)%360-180):g}°"+("W" if (x+180)%360-180<0 else "E")))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda y,_: "0°" if y==0 else f"{abs(y):g}°"+("S" if y<0 else "N")))
        ax.tick_params(labelsize=8,length=2)
    fig.suptitle("Receiver locations consistent with one second of rooftop RF",fontsize=17,y=.976,weight="bold")
    fig.text(.5,.93,EXAMPLE+"  ·  Clock "+rows["both"]["clock"]+"  ·  0.25° global inference grid",ha="center",fontsize=10)
    cb=fig.colorbar(img,cax=fig.add_axes([.88,.31,.018,.38]))
    cb.set_label("Probability density per million km²",fontsize=9)
    cb.ax.tick_params(labelsize=8)
    items=[Line2D([],[],ls="--",color="#263d44",label="Visible support"),Line2D([],[],color="#9c3018",label="90% contour"),
           Line2D([],[],ls=":",color="#9c3018",label="50% contour"),
           Line2D([],[],ls="none",marker="*",ms=10,markerfacecolor="#f6b23c",markeredgecolor="#20262c",label="Known roof · post-fit check")]
    fig.legend(handles=items,loc="lower center",bbox_to_anchor=(.49,.064),ncol=4,frameon=False,fontsize=8.5)
    fig.text(.5,.048,"Area-uniform surface prior. Midpoint rate uses a zero-centred 1 ppm Gaussian clock-bias prior.",ha="center",fontsize=8.5)
    fig.text(.5,.027,"Visibility shading retains tied densities. A unique 90% boundary can be undefined on a flat region. Geography: Natural Earth.",ha="center",fontsize=8.1)
    fig.savefig(OUT/"receiver-map.png",dpi=170,bbox_inches="tight",pad_inches=.18)
    plt.close(fig)


def receiver_areas(table):
    records=sorted({r["recording"] for r in table})
    scenarios=list(dict.fromkeys(r["scenario"] for r in table))
    rows={(r["recording"],r["scenario"]):r for r in table}
    assert len(records)==6
    vals=np.array([[float(rows[rec,k]["area90_km2"])/1e6 for rec in records] for k in scenarios])
    fig,ax=plt.subplots(figsize=(10,5.9),layout="constrained")
    cmap=plt.get_cmap("YlGnBu"); norm=LogNorm(vmin=vals.min(),vmax=vals.max())
    im=ax.imshow(vals,aspect="auto",cmap=cmap,norm=norm)
    for i,j in np.ndindex(vals.shape):
        v=vals[i,j]; red,green,blue,_=cmap(norm(v))
        luminance=.2126*red+.7152*green+.0722*blue
        ax.text(j,i,f"{v:.2f}" if v>=.1 else f"{v:.3f}",ha="center",va="center",fontsize=9,color="white" if luminance<.48 else "#142c33")
    ax.set_xticks(range(len(records)),[time_label(r) for r in records],fontsize=9)
    ax.set_yticks(range(len(scenarios)),[SCENARIO_LABELS.get(k,k.replace("-"," ")) for k in scenarios],fontsize=9)
    ax.set_xlabel("Recording start · 5 December 2026 (UTC)",fontsize=10,labelpad=8)
    ax.axhline(3.5,color="white",lw=3)
    ax.set_title("90% receiver-location area for each one-second recording\n",weight="bold",fontsize=15)
    ax.text(0,1.02,"Each cell gives millions of square kilometres under the indicated measurement and uncertainty assumptions.",transform=ax.transAxes,fontsize=9)
    cb=fig.colorbar(im,ax=ax,pad=.016,shrink=.85)
    cb.set_label("Million km² · logarithmic colour scale",fontsize=9)
    ax.tick_params(length=0)
    fig.savefig(OUT/"receiver-areas.png",dpi=170,bbox_inches="tight",pad_inches=.18)
    plt.close(fig)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--grid",type=Path,default=OUT/"grid-0.25")
    parser.add_argument("--latitude",type=float,required=True,help="Surveyed station latitude for the post-fit marker")
    parser.add_argument("--longitude",type=float,required=True,help="Surveyed station longitude for the post-fit marker")
    args=parser.parse_args()
    table=get_rows(args.grid/"areas.csv")
    receiver_map(args.grid,table,args.latitude,args.longitude)
    receiver_areas(table)
