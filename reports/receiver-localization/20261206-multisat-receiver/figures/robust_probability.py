"""Repeat the fixed whole-site-out probability check for the Student-t point fit."""
import csv
import json

import matplotlib.pyplot as plt
from matplotlib.colors import Normalize
from matplotlib.ticker import PercentFormatter
import numpy as np
from probability_map import HERE, STUDY, PRIMARY, SCALES, atlas, distance, estimate_map, evaluate, save, unit, world_base, write_csv

NS=[2,4,8,16]
LIMITS=[100,50]


def main():
    with (STUDY/"alias/all-finite.csv").open() as stream:
        err=np.full((256,8,4),np.nan)
        for row in csv.DictReader(stream):
            if row["method"]=="top-student":
                ix=(int(row["site"]),int(row["repeat"]),NS.index(int(row["n"])))
                assert np.isnan(err[ix])
                err[ix]=float(row["error_km"])
    assert np.isfinite(err).all()
    with np.load(STUDY/"sky/sequences.npz") as z:
        lat,lon=z["true_site_lat_deg"],z["true_site_lon_deg"]
    u=unit(lat,lon)
    dist=distance(u,u)
    glat=np.arange(-87.5,90,5)
    glon=np.arange(-177.5,180,5)
    LON,LAT=np.meshgrid(glon,glat)
    gdist=distance(unit(LAT,LON),u)
    land=atlas()
    fig=plt.figure(figsize=(16,7.3))
    gs=fig.add_gridspec(2,4,left=.04,right=.978,bottom=.18,top=.86,wspace=.20,hspace=.37)
    fig.text(.03,.957,"Chance of locating the receiver using the robust Student-t fit",weight="bold",fontsize=20)
    fig.text(.03,.904,"Background = 1,500 km spatial smoother · dots = eight-trial rates at simulated receiver sites",fontsize=12)
    xe,ye=np.deg2rad(np.arange(-180,181,5)),np.deg2rad(np.arange(-90,91,5))
    results,grid=[],[]
    for h,limit in enumerate(LIMITS):
        y=err<=limit
        site=y.mean(1)
        rng=np.random.default_rng(748950)
        _,base,models=evaluate(y,dist,rng)
        prob,ci,eff=estimate_map(site,gdist,rng)
        for k,n in enumerate(NS):
            ax=fig.add_subplot(gs[h,k],projection="mollweide")
            world_base(ax,land)
            ax.grid(False)
            im=ax.pcolormesh(xe,ye,prob[:,k].reshape(LAT.shape),norm=Normalize(0,1),cmap="cividis",shading="flat",zorder=1)
            ax.scatter(np.deg2rad(lon),np.deg2rad(lat),s=7,c=site[:,k],norm=im.norm,cmap=im.cmap,edgecolor="white",linewidth=.32,zorder=4)
            ax.grid(lw=.35,alpha=.34,color="#51666a")
            ax.set_title(f"N = {n}   ·   within {limit} km: {y[:,:,k].mean():.1%}",weight="bold",size=11,pad=7)
            for scale in SCALES:
                m=models[scale]
                results.append(dict(limit_km=limit,n=n,scale_km=scale,hits=int(y[:,:,k].sum()),trials=int(y[:,:,k].size),
                    fraction=y[:,:,k].mean(),brier_global=base[:,k].mean(),brier_spatial=m["loss"][:,k].mean(),
                    delta=m["mean"][k],delta_ci_low=m["ci"][0,k],delta_ci_high=m["ci"][1,k]))
            for idx,(ll,lt) in enumerate(zip(LON.ravel(),LAT.ravel(),strict=True)):
                grid.append(dict(n=n,limit_km=limit,latitude_deg=lt,longitude_deg=ll,probability=prob[idx,k],
                    ci95_low=ci[0,idx,k],ci95_high=ci[1,idx,k],effective_local_sites=eff[idx]))
    cb=fig.colorbar(im,cax=fig.add_axes([.28,.080,.45,.026]),orientation="horizontal",ticks=[0,.25,.5,.75,1])
    cb.ax.xaxis.set_major_formatter(PercentFormatter(1))
    cb.set_label("Probability of an error within the indicated distance")
    save(fig,"robust-world-probability.png")
    write_csv("robust-probability-validation.csv",results)
    write_csv("robust-world-probability-grid.csv.gz",grid)
    primary=[r for r in results if r["scale_km"]==PRIMARY]
    (HERE/"robust-probability-summary.json").write_text(json.dumps(primary,indent=2)+"\n")
    for r in primary:
        print(r["limit_km"],r["n"],r["hits"],r["fraction"],r["delta"],r["delta_ci_low"],r["delta_ci_high"],flush=True)
    print("Sensitivity fits with lower mean held-out Brier:",[(r["limit_km"],r["n"],r["scale_km"]) for r in results if r["delta"]<0])


if __name__=="__main__":
    main()
