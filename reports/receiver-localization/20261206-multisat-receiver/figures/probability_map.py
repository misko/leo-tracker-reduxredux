"""Test a spatial smoother against the leave-whole-site-out global baseline."""
import csv
import gzip
import json
from pathlib import Path

import matplotlib.pyplot as plt
from matplotlib.colors import Normalize
from matplotlib.ticker import PercentFormatter
import numpy as np
from plot_results import HERE, STUDY, COUNTS, INK, atlas, clean, grid_figure, load_records, save, world_base

SCALES = [750,1500,3000]
PRIMARY = 1500
PRIOR_SITES = 2
R_EARTH_KM = 6371.0088


def unit(lat,lon):
    p,l=np.deg2rad(lat).ravel(),np.deg2rad(lon).ravel()
    return np.stack([np.cos(p)*np.cos(l),np.cos(p)*np.sin(l),np.sin(p)],axis=1)


def distance(x,y):
    return R_EARTH_KM*np.arccos(np.clip(x@y.T,-1.,1.))


def kernel(dist,scale):
    return np.exp(-.5*(dist/scale)**2)


def prediction(w,site_rates,global_rate):
    return (w@site_rates+PRIOR_SITES*global_rate)/(w.sum(1,keepdims=True)+PRIOR_SITES)


def evaluate(y,dist,rng):
    site=y.mean(1)
    global_cv=(site.sum(0)-site)/(len(site)-1)
    base_loss=((y-global_cv[:,None,:])**2).mean(1)
    sampled=rng.integers(0,len(site),(2500,len(site)))
    results={}
    for scale in SCALES:
        w=kernel(dist,scale)
        np.fill_diagonal(w,0.)
        pred=prediction(w,site,global_cv)
        loss=((y-pred[:,None,:])**2).mean(1)
        delta=loss-base_loss
        boot=delta[sampled].mean(1)
        results[scale]=dict(prediction=pred,loss=loss,delta=delta,mean=delta.mean(0),
                            ci=np.percentile(boot,[2.5,97.5],axis=0))
    return global_cv,base_loss,results


def estimate_map(site_rates,dist,rng):
    w=kernel(dist,PRIMARY)
    n=len(site_rates)
    point=prediction(w,site_rates,site_rates.mean(0))
    # Resample all observations for each bootstrap site together.
    b=500
    frequency=rng.multinomial(n,np.full(n,1/n),size=b).T
    numerator=np.einsum("sk,sb->sbk",site_rates,frequency)
    global_draw=(frequency.T@site_rates)/n
    ci=np.empty((2,len(w),site_rates.shape[1]))
    for lo in range(0,len(w),80):
        part=w[lo:lo+80]
        den=(part@frequency+PRIOR_SITES)[:,:,None]
        pred=(np.einsum("xs,sbk->xbk",part,numerator,optimize=True)+PRIOR_SITES*global_draw)/den
        ci[:,lo:lo+len(part)]=np.percentile(pred,[2.5,97.5],axis=1)
    eff=w.sum(1)**2/(w*w).sum(1)
    return point,ci,eff


def write_csv(name,rows):
    opener=gzip.open if name.endswith(".gz") else open
    with opener(HERE/name,"wt",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def map_plot(lat,lon,site,gridlat,gridlon,point):
    surf=point.reshape(len(gridlat),len(gridlon),len(COUNTS))
    fig,axes,note=grid_figure("Chance of locating the receiver within 100 km",
                "Background = 1,500 km spatial smoother · dots = individual site rates from eight sequences · same probability scale throughout")
    x,y=np.deg2rad(np.arange(-180,181,5)),np.deg2rad(np.arange(-90,91,5))
    land=atlas()
    for k,(n,ax) in enumerate(zip(COUNTS,axes,strict=True)):
        world_base(ax,land)
        ax.grid(False)
        im=ax.pcolormesh(x,y,surf[:,:,k],norm=Normalize(0,1),cmap="cividis",shading="flat",zorder=1,rasterized=True)
        ax.scatter(np.deg2rad(lon),np.deg2rad(lat),s=9,c=site[:,k],norm=im.norm,cmap=im.cmap,
                   edgecolor="white",linewidth=.32,zorder=4)
        ax.grid(lw=.35,alpha=.34,color="#51666a")
        ax.set_title(f"{n} satellite{'s' if n>1 else ''}  ·  overall {site[:,k].mean():.1%}",size=12,weight="bold",pad=7)
    note.text(0,.9,"Probability of error ≤100 km",size=13,weight="bold",transform=note.transAxes)
    cb=fig.colorbar(im,cax=note.inset_axes([.02,.66,.90,.09]),orientation="horizontal",ticks=[0,.25,.5,.75,1])
    cb.ax.xaxis.set_major_formatter(PercentFormatter(1))
    note.text(0,.37,"Each dot has only eight outcomes. Dot color\ntherefore moves in 12.5 percentage-point steps.",
              size=9.8,linespacing=1.5,transform=note.transAxes)
    note.text(0,.04,"Validation withholds all eight observations from\none site before predicting there. The companion\nfigure shows predictive skill and map uncertainty.",
              size=9.6,linespacing=1.4,transform=note.transAxes)
    save(fig,"world-probability-100km.png")


def check_plot(site,base_loss,results,grid_ci,lat_grid):
    fig,axs=plt.subplots(1,2,figsize=(12.4,4.8),layout="constrained")
    fig.suptitle("Can nearby locations predict success at an unseen site?",weight="bold",fontsize=15)
    x=np.arange(len(COUNTS))
    colors=["#a37237","#126883","#744589"]
    for k,scale in enumerate(SCALES):
        d=results[scale]
        delta=d["mean"];ci=d["ci"]
        axs[0].errorbar(x+.08*(k-1),delta,yerr=[delta-ci[0],ci[1]-delta],marker="o",ls="-",
                        capsize=2.5,color=colors[k],label=f"{scale:,} km" + (" (primary)" if scale==PRIMARY else ""),lw=1.25)
    axs[0].axhline(0,color=INK,ls="--",lw=.9)
    axs[0].set(title="Leave-one-site-out Brier loss",ylabel="Spatial predictor minus global baseline")
    axs[0].legend(fontsize=8)
    width=(grid_ci[1]-grid_ci[0])*100
    weighted=np.cos(np.deg2rad(lat_grid.ravel()))
    q=[]
    for k in range(width.shape[1]):
        order=np.argsort(width[:,k])
        cum=np.cumsum(weighted[order])
        q.append(np.interp([.10,.50,.90],cum/cum[-1],width[order,k]))
    q=np.array(q).T
    axs[1].fill_between(x,q[0],q[2],color="#b5dada",label="Middle 80% of Earth area")
    axs[1].plot(x,q[1],"o-",color="#146968",label="Median across Earth area",lw=1.5)
    axs[1].set(ylabel="Width (percentage points)",title="95% site-bootstrap interval on mapped probability",ylim=(0,None))
    axs[1].legend(fontsize=9)
    for ax in axs:
        clean(ax);ax.set_xticks(x,COUNTS);ax.set_xlabel("Distinct satellites observed")
    save(fig,"world-probability-validation.png")


def main():
    err,_,_=load_records()
    assert err.shape==(256,8,5)
    y=(err<=100.)
    site=y.mean(1)
    with np.load(STUDY/"sky/sequences.npz") as z:
        lat,lon=z["true_site_lat_deg"],z["true_site_lon_deg"]
    u=unit(lat,lon)
    rng=np.random.default_rng(748950)
    global_cv,base_loss,models=evaluate(y,distance(u,u),rng)
    assert np.allclose(global_cv[0],site[1:].mean(0))
    # A held-out site's outcomes must not change its own predictions.
    altered=y.copy();altered[0]=1-y[0]
    alt,_,models2=evaluate(altered,distance(u,u),np.random.default_rng(1))
    assert np.allclose(global_cv[0],alt[0])
    for scale in SCALES:
        assert np.allclose(models[scale]["prediction"][0],models2[scale]["prediction"][0])
    gridlat=np.arange(-87.5,90,5)
    gridlon=np.arange(-177.5,180,5)
    LON,LAT=np.meshgrid(gridlon,gridlat)
    point,ci,eff=estimate_map(site,distance(unit(LAT,LON),u),rng)
    assert (point>=0).all() and (point<=1).all()
    stats=[]
    for k,n in enumerate(COUNTS):
        for scale in SCALES:
            m=models[scale]
            stats.append(dict(n=n,scale_km=scale,events=int(y[:,:,k].sum()),trials=int(y[:,:,k].size),
                probability=site[:,k].mean(),brier_global=base_loss[:,k].mean(),brier_spatial=m["loss"][:,k].mean(),
                delta_brier=m["mean"][k],delta_ci_low=m["ci"][0,k],delta_ci_high=m["ci"][1,k]))
    write_csv("probability-validation.csv",stats)
    test_rows=[]
    for j in range(len(site)):
        for k,n in enumerate(COUNTS):
            test_rows.append(dict(case=j,latitude_deg=lat[j],longitude_deg=lon[j],n=n,hits=int(y[j,:,k].sum()),
                trials=8,observed=site[j,k],pooled_heldout=global_cv[j,k],**{
                    f"spatial_{scale}km_heldout":models[scale]["prediction"][j,k] for scale in SCALES}))
    write_csv("probability-sites.csv",test_rows)
    grid_rows=[]
    for j,(la,lo) in enumerate(zip(LAT.ravel(),LON.ravel(),strict=True)):
        for k,n in enumerate(COUNTS):
            grid_rows.append(dict(latitude_deg=la,longitude_deg=lo,n=n,p_within_100km=point[j,k],
                  ci95_low=ci[0,j,k],ci95_high=ci[1,j,k],effective_local_sites=eff[j]))
    write_csv("world-probability-grid.csv.gz",grid_rows)
    map_plot(lat,lon,site,gridlat,gridlon,point)
    check_plot(site,base_loss,models,ci,LAT)
    weight=np.cos(np.deg2rad(LAT.ravel()))
    def weighted_q(arr):
        out=[]
        for col in arr.T:
            ix=np.argsort(col);cum=np.cumsum(weight[ix])
            out.append(np.interp([.10,.50,.90],cum/cum[-1],col[ix]).tolist())
        return out
    result=dict(sites=256,repeats=8,primary_scale_km=PRIMARY,shrinkage_pseudo_sites=PRIOR_SITES,
         global_rates=site.mean(0).tolist(),effective_local_sites_p10_p50_p90=weighted_q(eff[:,None])[0],
         grid_rates_p10_p50_p90=weighted_q(point),grid_interval_widths_p10_p50_p90=weighted_q(ci[1]-ci[0]),
         primary=[r for r in stats if r["scale_km"]==PRIMARY],seed=748950)
    (HERE/"probability-summary.json").write_text(json.dumps(result,indent=2)+"\n")


if __name__=="__main__":
    main()
