"""Report paired, finite-clock Student and Gaussian point errors for every simulated site."""
import csv
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm
import numpy as np

from run_robust import distance_km

OUT=Path(__file__).resolve().parent
ROOT=OUT.parent
sys.path.insert(0,str(ROOT/"figures"))
from plot_results import atlas,world_base

NS=(2,4,8,16)
DS=("top-gaussian-empirical","top-student")
MARKS=("Empirical Gaussian joint mode","Student joint mode","Gaussian posterior mean")
COLORS=("#ad711c","#116a54","#395482")


def read(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def write(path,rows):
    with path.open("w") as f:
        wr=csv.DictWriter(f,fieldnames=rows[0])
        wr.writeheader()
        wr.writerows(rows)


def summarize():
    table=read(OUT/"all-finite.csv")
    shape=(8,256,len(NS),3)
    err=np.full(shape,np.nan)
    look={}
    for r in table:
        rep,site,n,m=int(r["repeat"]),int(r["site"]),int(r["n"]),r["method"]
        err[rep,site,NS.index(n),DS.index(m)]=float(r["error_km"])
        look[rep,site,n,m]=r
    for r in read(ROOT/"inference/prefixes.csv"):
        n=int(r["n"])
        if r["method"]=="shared-clock" and n in NS:
            err[int(r["repeat"]),int(r["case"]),NS.index(n),2]=float(r["error_km"])
    assert np.isfinite(err).all()
    with np.load(ROOT/"sky/sequences.npz") as sky:
        lat=sky["true_site_lat_deg"]
        lon=sky["true_site_lon_deg"]
    checks={}
    for r in read(OUT/"all-finite-check.csv"):
        n,m=int(r["n"]),r["method"]
        other=look[int(r["repeat"]),int(r["site"]),n,m]
        delta=distance_km(*map(float,[other["lat"],other["lon"],r["lat"],r["lon"]]))
        checks.setdefault((n,m),[]).append(delta)
    ver=[dict(n=n,method=m,sites=len(x),median_shift_km=np.median(x),p90_shift_km=np.quantile(x,.9),
              max_shift_km=max(x)) for (n,m),x in checks.items()]
    write(OUT/"finite-grid-check.csv",ver)
    summary={}
    rows=[]
    names=(*DS,"gaussian-posterior-mean")
    for j,n in enumerate(NS):
        summary[n]={}
        for k,name in enumerate(names):
            e=err[:,:,j,k]
            summary[n][name]=dict(count=e.size,median_km=np.median(e),p90_km=np.quantile(e,.9),
                p95_km=np.quantile(e,.95),within_100_km_count=int(np.sum(e<=100)),
                within_100_km_frac=float(np.mean(e<=100)))
            for site in range(256):
                q=e[:,site]
                rows.append(dict(site=site,n=n,latitude=lat[site],longitude=lon[site],method=name,
                    sequences=len(q),median_km=np.median(q),p90_km=np.quantile(q,.9),within100_frac=np.mean(q<=100)))
        summary[n]["student_beats_paired_empirical_gaussian"]=int(np.sum(err[:,:,j,1]<err[:,:,j,0]))
        summary[n]["equal_point_errors"]=int(np.sum(err[:,:,j,1]==err[:,:,j,0]))
    (OUT/"finite-summary.json").write_text(json.dumps(summary,indent=2)+"\n")
    write(OUT/"finite-sites.csv",rows)

    fig,ax=plt.subplots(1,3,figsize=(12.2,4.25),layout="constrained")
    for k,(name,color) in enumerate(zip(MARKS,COLORS,strict=True)):
        e=err[:,:,:,k].reshape(-1,len(NS))
        for axis,y in zip(ax,[np.median(e,axis=0),np.quantile(e,.9,axis=0),100*np.mean(e<=100,axis=0)],strict=True):
            axis.plot(np.arange(4),y,"o-",color=color,linewidth=2,label=name)
    for a,title in zip(ax,["Median position error","90th-percentile error","Within 100 km"],strict=True):
        a.set_title(title,weight="bold")
        a.set_xticks(range(4),NS)
        a.set_xlabel("Distinct satellites")
        a.grid(axis="y",alpha=.3)
    for a in ax[:2]:
        a.set_yscale("log")
        a.set_ylabel("Great-circle distance (km)")
    ax[2].set_ylim(0,103)
    ax[2].set_ylabel("Fraction of sequences (%)")
    fig.suptitle("Surface receiver from one-second RF observations\n256 sites × 8 historical sky and noise draws",size=15,weight="bold")
    fig.legend(*ax[0].get_legend_handles_labels(),loc="outside lower center",ncol=3,frameon=False)
    fig.savefig(OUT/"finite-estimators.png",dpi=165)
    plt.close(fig)
    land=atlas()
    fig,axes=plt.subplots(2,2,figsize=(12.6,7.5),subplot_kw={"projection":"mollweide"})
    norm=LogNorm(vmin=10,vmax=1000,clip=True)
    for j,(n,a) in enumerate(zip(NS,axes.ravel(),strict=True)):
        world_base(a,land)
        im=a.scatter(np.deg2rad(lon),np.deg2rad(lat),c=np.median(err[:,:,j,1],axis=0),
            cmap="magma_r",norm=norm,s=22,linewidths=.25,edgecolors="white",zorder=4)
        a.set_title(f"{n} satellites",fontsize=13,weight="bold")
    fig.suptitle("Student point-estimate error at the 256 simulated receivers",fontsize=16,weight="bold")
    fig.text(.5,.918,"Each point shows the median of eight emitter and noise draws in historical skies.",ha="center",fontsize=11)
    fig.subplots_adjust(left=.04,right=.96,top=.86,bottom=.16,wspace=.12,hspace=.23)
    bar=fig.colorbar(im,cax=fig.add_axes([.22,.075,.56,.023]),orientation="horizontal",extend="both")
    bar.set_label("Median position error (km)")
    bar.set_ticks([10,25,50,100,250,500,1000],labels=["10","25","50","100","250","500","1,000"])
    fig.savefig(OUT/"finite-student-sites.png",dpi=165)
    plt.close(fig)
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    summarize()
