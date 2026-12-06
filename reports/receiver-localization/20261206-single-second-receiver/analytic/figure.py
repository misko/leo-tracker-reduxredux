"""Draw the two exact measurements as contours on the visible surface."""
from pathlib import Path
import sys
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter
from solve import AXES,candidates

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from map_receiver import surface


def lonlat(r):
    n=r/AXES**2
    return np.degrees(np.arctan2(n[1],n[0])),np.degrees(np.arctan2(n[2],np.hypot(*n[:2])))


def main():
    with np.load(HERE.parent/"global256/orbits.npz") as z:
        p,v,a,g,h=[z[key][0] for key in ("true_p","true_v","true_a","true_range_rate_mps","true_range_accel_mps2")]
    lon,lat=lonlat(p)
    lons=np.linspace(lon-26,lon+26,650)
    lats=np.linspace(lat-25,lat+25,625)
    r,up=surface(lats[:,None],lons[None,:])
    delta=p-r
    distance=np.linalg.norm(delta,axis=-1)
    u=delta/distance[...,None]
    geo_rate=u@v
    geo_slope=u@a+(v@v-geo_rate**2)/distance
    visible=np.sum(u*up,axis=-1)>0
    roots=candidates(p,v,a,g,h)
    fig,ax=plt.subplots(figsize=(7.4,5.4),layout="constrained")
    ax.contourf(lons,lats,visible.astype(float),levels=[.5,1.1],colors=["#eff4f5"])
    ax.contour(lons,lats,visible.astype(float),levels=[.5],colors=["#94a5a5"],linewidths=1)
    colors=("#a4490a","#196a84")
    for field,value,col in ((geo_rate,g,colors[0]),(geo_slope,h,colors[1])):
        ax.contour(lons,lats,np.where(visible,field,np.nan),levels=[value],colors=[col],linewidths=2.25)
    ax.scatter(lon,lat,marker="+",s=90,color="#667576",zorder=5)
    for r in roots:
        lng,phi=lonlat(r)
        x=lon+(lng-lon+180)%360-180
        ax.scatter(x,phi,s=70,marker="o",facecolor="white",edgecolor="#17262c",lw=2,zorder=6)
    handles=[Line2D([],[],color=colors[0],lw=2.25,label=f"Range rate  {g:,.0f} m/s"),
             Line2D([],[],color=colors[1],lw=2.25,label=f"Range acceleration  {h:.2f} m/s²"),
             Line2D([],[],marker="o",markerfacecolor="white",markeredgecolor="#17262c",markeredgewidth=1.8,ls="none",label="Exact receiver candidate"),
             Line2D([],[],marker="+",color="#667576",ls="none",label="Satellite subpoint")]
    ax.legend(handles=handles,loc="upper right",bbox_to_anchor=(1.00,1.00),fontsize=8.7,framealpha=.95)
    ax.set_aspect(1/np.cos(np.deg2rad(lat)))
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x,_:f"{abs((x+180)%360-180):g}°"+("W" if (x+180)%360<180 else "E")))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda y,_:f"{abs(y):g}°"+("S" if y<0 else "N")))
    ax.set(xlabel="Longitude",ylabel="Geodetic latitude",title="First of the 256 simulated receivers  ·  shaded area is above the horizon")
    fig.suptitle("Two locations give exactly the same rate and slope",weight="bold",fontsize=16)
    ax.spines[["top","right"]].set_visible(False)
    fig.savefig(HERE/"two-solutions.png",dpi=165)


if __name__=="__main__":main()
