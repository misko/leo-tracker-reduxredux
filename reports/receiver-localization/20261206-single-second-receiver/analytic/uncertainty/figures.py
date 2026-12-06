"""Show measured effects of carrying FULLSAMP07 trajectory alternatives."""
import sys
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.colors import LogNorm
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter
import numpy as np

from replay_regions import OUT,ROOT,read,states_and_weights
sys.path.insert(0,str(OUT.parent))
from solve import candidates, AXES
from plot import ATLAS, coast_segments, map_window, time_label


def make_maps(folder,rows):
    rec=sorted({r["recording"] for r in rows})[0]
    table={r["method"]:r for r in rows if r["recording"]==rec}
    with np.load(folder/(rec+".npz")) as f:
        lon,lat=f["lon"],f["lat"]
        methods=("single","candidates","transferred")
        ds={k:f[k].astype(float)*1e6 for k in methods}
    selected=np.logical_or.reduce([ds[k]>=float(table[k]["cut90"])*1e6 for k in methods])
    wrap,win=map_window(lon,lat,selected)
    west,east,south,north=win
    west,east=west-3,east+3
    win=(west,east,south,north)
    xx=np.where((wrap(lon)>=west-1)&(wrap(lon)<=east+1))[0]
    xx=xx[np.argsort(wrap(lon[xx]))]
    yy=np.where((lat>=south-1)&(lat<=north+1))[0]
    with np.load(ATLAS) as atlas:
        segments=coast_segments(atlas,wrap,win)
    rate=next(r for r in read(ROOT/"rates/rates.csv") if r["recording"]==rec)
    fit=[r for r in read(ROOT/"blind-state/candidates.csv") if r["recording"]==rec]
    states,_,winner=states_and_weights(fit)
    roots=candidates(*states[winner][1:],float(rate["rate_mps"]),float(rate["accel_mps2"]))
    fig,axes=plt.subplots(1,3,figsize=(10.2,5.1))
    fig.subplots_adjust(top=.81,bottom=.19,right=.90,wspace=.15,left=.06)
    names=("One winning trajectory","RF-weighted alternatives","Alternatives + historical errors")
    norm=LogNorm(.012,max(x.max() for x in ds.values()))
    for j,(ax,k,label) in enumerate(zip(axes,methods,names)):
        dens=ds[k][np.ix_(yy,xx)]
        im=ax.pcolormesh(wrap(lon[xx]),lat[yy],np.ma.masked_less(dens,norm.vmin),cmap="YlGnBu",norm=norm,shading="nearest",rasterized=True)
        ax.add_collection(LineCollection(segments,colors="#657176",linewidths=.42,alpha=.8))
        ax.contour(wrap(lon[xx]),lat[yy],dens,levels=[float(table[k]["cut90"])*1e6],colors="#973e14",linewidths=1.3)
        for r in roots:
            n=r/AXES**2
            lng,phi=np.rad2deg([np.arctan2(n[1],n[0]),np.arctan2(n[2],np.hypot(*n[:2]))])
            ax.plot(wrap(lng),phi,marker="+",c="#1d1728",ms=8,ls="none",mew=1.5)
        ax.set(xlim=(west,east),ylim=(south,north),aspect=1/np.cos(np.deg2rad((south+north)/2)),
               title=label+"\n"+f"{float(table[k]['area90_km2']):,.0f} km²")
        ax.xaxis.set_major_formatter(FuncFormatter(lambda x,_:f"{abs(x):g}°W"))
        ax.set_xticks([i for i in range(-180,0,10) if west+1<i<east-1])
        ax.set_xlabel("Longitude")
        if j: ax.tick_params(labelleft=False)
        else: ax.set_ylabel("Latitude (°)")
    fig.suptitle("How satellite-state uncertainty changes the receiver map",weight="bold",y=.99,fontsize=15)
    fig.text(.47,.92,rec+"   ·   Same one-second timing measurements and clock priors in all panels",ha="center",fontsize=9)
    cax=fig.add_axes([.924,.30,.013,.36]);colorbar=fig.colorbar(im,cax=cax)
    colorbar.set_label("Density per million km²",fontsize=9)
    handles=[Line2D([],[],color="#973e14",label="Nominal 90% region"),
             Line2D([],[],marker="+",ls="none",color="#1d1728",label="Exact roots for the single winning state and zero clock bias")]
    fig.legend(handles=handles,loc="lower center",bbox_to_anchor=(.48,.016),ncol=2,frameon=False,fontsize=9)
    fig.savefig(OUT/"uncertain-intersections.png",dpi=165,bbox_inches="tight")
    plt.close(fig)


def make_areas(rows):
    recordings=sorted({r["recording"] for r in rows})
    get=lambda rec,k:float(next(r for r in rows if r["recording"]==rec and r["method"]==k)["area90_km2"])/1000
    fig,ax=plt.subplots(figsize=(8.8,4.6),layout="constrained")
    methods=(("single","One winning trajectory","#464f60","o"),
             ("candidates","RF-weighted alternatives","#237665","s"),
             ("transferred","With historical state errors","#1873a3","+"),
             ("transferred_high_drift","With larger clock drift","#af521a","D"))
    for i,rec in enumerate(recordings):
        ax.plot([min(get(rec,m[0]) for m in methods),max(get(rec,m[0]) for m in methods)],[i,i],c="#d5d6d9",zorder=1)
    for k,label,color,marker in methods:
        a=[get(r,k) for r in recordings]
        ax.scatter(a,np.arange(len(a)),s=54 if marker=="+" else 43,marker=marker,
                   color=color if marker=="+" else None,facecolors="none" if marker=="s" else color,
                   edgecolors=None if marker=="+" else color,label=label,zorder=3,linewidths=1.6)
    ax.set(yticks=range(len(recordings)),yticklabels=[time_label(r) for r in recordings],ylim=(len(recordings)-.45,-.55),
           ylabel="Recording start (UTC)",xlabel="Nominal 90% receiver area (thousands of km², log scale)",xscale="log",
           xticks=[70,100,200,500,1000,1500],xticklabels=["70","100","200","500","1,000","1,500"])
    ax.spines[["top","right"]].set_visible(False);ax.grid(axis="x",alpha=.18)
    ax.set_title("Which uncertainties enlarge the geographic region?",loc="left",weight="bold")
    fig.legend(*ax.get_legend_handles_labels(),loc="outside lower center",ncol=2,frameon=False,fontsize=9)
    fig.savefig(OUT/"area-ablation.png",dpi=160)
    plt.close(fig)


if __name__=="__main__":
    folder=OUT/"grid-0.25"
    rows=read(folder/"regions.csv")
    make_maps(folder,rows)
    make_areas(rows)
