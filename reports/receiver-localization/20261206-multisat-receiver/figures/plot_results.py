"""Map the historical sky geometry and summarize paired global receiver inversions."""
import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm, TwoSlopeNorm
from matplotlib.ticker import FuncFormatter
import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.stats import spearmanr

HERE = Path(__file__).resolve().parent
STUDY = HERE.parent
ATLAS = HERE.parents[3]/"tools/rooftop_burst_replay/ground-track-geography.npz"
COUNTS = [1,2,4,8,16]
COLORS = ["#573b83","#365a9b","#197d98","#27836a","#a5681a"]
INK = "#172d3a"
plt.rcParams.update({"font.size":10,"axes.labelcolor":INK,"axes.titlecolor":INK,"text.color":INK,
                     "xtick.color":INK,"ytick.color":INK,"figure.facecolor":"white","savefig.facecolor":"white",
                     "axes.spines.top":False,"axes.spines.right":False})


def clean(ax):
    ax.set_axisbelow(True)
    ax.grid(axis="y",alpha=.28,zorder=0)


def world_base(ax, land):
    x, y = np.deg2rad(np.arange(-180+.125,180,.75)), np.deg2rad(np.arange(-90+.125,90,.75))
    ax.set_facecolor("#edf2f4")
    ax.contourf(x,y,land,levels=[.5,1.5],colors=["#deded7"],zorder=0)
    ax.contour(x,y,land,levels=[.5],colors=["#53696f"],linewidths=.34,zorder=2,alpha=.83)
    ax.set_xticks(np.deg2rad([-120,-60,0,60,120]))
    ax.set_yticks(np.deg2rad([-60,-30,0,30,60]))
    ax.tick_params(labelsize=7)
    ax.grid(lw=.45,alpha=.35,color="#677c84",zorder=3)


def atlas():
    with np.load(ATLAS) as z:
        return z["world"][::-3,::3] == 1


def grid_figure(title,subtitle):
    fig = plt.figure(figsize=(14.8,7.25))
    gs = fig.add_gridspec(2,3,left=.035,right=.974,bottom=.06,top=.83,wspace=.23,hspace=.34)
    fig.text(.034,.957,title,ha="left",fontsize=21,weight="bold")
    fig.text(.035,.908,subtitle,ha="left",fontsize=12)
    axes = [fig.add_subplot(gs[i//3,i%3],projection="mollweide") for i in range(5)]
    note = fig.add_subplot(gs[1,2])
    note.axis("off")
    return fig,axes,note


def save(fig,name):
    fig.savefig(HERE/name,dpi=165,bbox_inches="tight",pad_inches=.2)
    plt.close(fig)


def geometry_plot():
    data = np.load(HERE/"world-geometry.npz")
    stats = json.loads((HERE/"world-geometry.json").read_text())
    radius=data["radius_km"][1]
    median=np.array(stats["weighted_cell_median_radius_p10_p50_p90_km"])[:,1]
    relative=100*(radius/median-1)
    land=atlas()
    fig,axes,note=grid_figure("How satellite geometry changes with location",
                              f"5° cells · median local 90% ellipse size across {stats['epochs']} archived skies and {stats['draws_per_epoch_cell']} satellite draws per sky")
    x,y=np.deg2rad(np.arange(-180,181,5)),np.deg2rad(np.arange(-90,91,5))
    for k,(ax,n) in enumerate(zip(axes,COUNTS,strict=True)):
        world_base(ax,land)
        ax.grid(False)
        im=ax.pcolormesh(x,y,relative[:,:,k],norm=TwoSlopeNorm(vmin=-18,vcenter=0,vmax=18),
                         cmap="RdBu_r",shading="flat",rasterized=True,zorder=1)
        ax.grid(lw=.4,alpha=.29,color="#687c84")
        ax.set_title(f"{n} satellite{'s' if n>1 else ''}  ·  global median {median[k]:,.0f} km",size=12,weight="bold",pad=7)
    note.text(0,.90,"Relative to the median for that N",weight="bold",size=13,transform=note.transAxes)
    cb=fig.colorbar(im,cax=note.inset_axes([.03,.65,.89,.10]),orientation="horizontal",extend="both",ticks=[-15,0,15])
    cb.ax.xaxis.set_major_formatter(FuncFormatter(lambda x,p:f"{x:g}%"))
    note.text(0,.37,"Blue = smaller local uncertainty\nRed = larger local uncertainty",size=11,linespacing=1.5,transform=note.transAxes)
    note.text(0,.04,"Sizes are radii of equal-area circles.\nFine geographic variation includes sampling noise.\nDistant alternative solutions are outside this metric.",
              size=9.5,linespacing=1.5,transform=note.transAxes)
    save(fig,"world-geometry.png")


def load_records():
    inp=STUDY/"inference/prefixes.csv"
    paths=[inp] if inp.is_file() else sorted(inp.parent.glob("repeat[0-9].csv"))
    source=[]
    for path in paths:
        with path.open() as stream:
            source.extend(r for r in csv.DictReader(stream) if r["method"]=="shared-clock")
    site=sorted({int(r["case"]) for r in source})
    rep=sorted({int(r["repeat"]) for r in source})
    assert site==list(range(256)) and rep==list(range(8))
    key={(int(r["case"]),int(r["repeat"]),int(r["n"])):r for r in source}
    assert len(key)==len(source)==len(site)*len(rep)*len(COUNTS)
    def array(name,boolean=False):
        def value(s):
            if boolean:
                assert str(s).lower() in ("true","false","0","1","0.0","1.0")
                return str(s).lower() in ("true","1","1.0")
            return float(s)
        return np.array([[[value(key[i,j,n][name]) for n in COUNTS] for j in rep] for i in site])
    err=array("error_km")
    area=array("area90_km2")
    cov=array("covered90",True)
    assert np.isfinite(err).all() and np.isfinite(area).all() and (area>0).all()
    return err,area,cov


def stats_plot(err,area,cov):
    fig,axs=plt.subplots(2,2,figsize=(12,8.6),layout="constrained")
    fig.suptitle("Receiver position from successive distinct satellites",weight="bold",fontsize=19)
    x=np.arange(5)
    flat=err.reshape(-1,5)
    area=area.reshape(-1,5)
    for k,n in enumerate(COUNTS):
        values=np.sort(flat[:,k])
        axs[0,0].plot(values,np.arange(1,len(values)+1)/len(values),color=COLORS[k],lw=2,label=f"N = {n}")
    axs[0,0].set(xscale="log",xlabel="Distance from simulated receiver (km)",ylabel="Fraction of sequences at or below error",
                 title="Distribution of position errors",ylim=(0,1.01))
    axs[0,0].legend(ncol=2,fontsize=9)
    p10,p50,p90=np.percentile(flat,[10,50,90],axis=0)
    axs[0,1].fill_between(x,p10,p90,color="#beccde",alpha=.70,label="10th–90th percentile")
    axs[0,1].plot(x,p50,"o-",color="#1e576e",lw=2,label="Median")
    axs[0,1].set(yscale="log",ylabel="Position error (km)",title="Typical error and spread")
    axs[0,1].legend()
    r10,r50,r90=np.percentile(np.sqrt(area/np.pi),[10,50,90],axis=0)
    axs[1,0].fill_between(x,r10,r90,color="#abd4c8",alpha=.64,label="10th–90th percentile")
    axs[1,0].plot(x,r50,"o-",color="#146d58",label="Median",lw=2)
    axs[1,0].set(yscale="log",ylabel="Equal-area radius (km)",title="Size of the global 90% probability region")
    axs[1,0].legend()
    # Resample sites as blocks, keeping all N and all repeat observations together.
    per_site=cov.mean(axis=1)
    rng=np.random.default_rng(7682406)
    boot=per_site[rng.integers(0,len(err),(1500,len(err)))].mean(axis=1)
    lo,hi=np.quantile(boot,[.025,.975],axis=0)*100
    observed=per_site.mean(axis=0)*100
    axs[1,1].fill_between(x,lo,hi,color="#eed7b8",alpha=.85,label="95% site-bootstrap interval")
    axs[1,1].plot(x,observed,"o-",color="#91572b",lw=2,label="Observed coverage")
    axs[1,1].axhline(90,color=INK,ls="--",lw=1.2,label="Nominal 90%")
    axs[1,1].set(ylabel="True receiver inside region (%)",title="Calibration against simulated truth",
                 ylim=(max(0,min(82,float(np.min(lo))-2)),min(101,max(99,float(np.max(hi))+2))))
    axs[1,1].legend(fontsize=8,loc="best")
    for ax in axs.flat: clean(ax)
    for ax in (axs[0,1],axs[1,0],axs[1,1]):
        ax.set_xticks(x,COUNTS);ax.set_xlabel("Distinct satellites observed")
    save(fig,"position-errors.png")


def empirical_maps(err,lat,lon):
    med=np.median(err,axis=1)
    land=atlas()
    fig,axes,note=grid_figure("Receiver position error at the 256 simulated sites",
                              f"At each of 256 original receiver locations, color shows the median position error over {err.shape[1]} distinct sequences")
    lo,hi=np.quantile(med,[.0075,.995])
    norm=LogNorm(vmin=lo,vmax=hi)
    for k,(ax,n) in enumerate(zip(axes,COUNTS,strict=True)):
        world_base(ax,land)
        pts=ax.scatter(np.deg2rad(lon),np.deg2rad(lat),c=med[:,k],norm=norm,cmap="viridis_r",
                       s=18,edgecolor="white",linewidth=.35,zorder=5)
        ax.set_title(f"{n} satellite{'s' if n>1 else ''}",size=12,weight="bold",pad=7)
    note.text(0,.89,"Receiver position error (km)",size=13,weight="bold",transform=note.transAxes)
    cb=fig.colorbar(pts,cax=note.inset_axes([.03,.64,.89,.10]),orientation="horizontal",extend="both")
    ticks=[x for x in [1,3,10,30,100,300,1000,3000] if lo<x<hi]
    cb.set_ticks(ticks,labels=[str(t) for t in ticks])
    cb.minorticks_off()
    note.text(0,.34,"One shared scale across all five maps.\nEach dot is at the receiver’s true location.",
              size=10.5,linespacing=1.5,transform=note.transAxes)
    note.text(0,.10,"The same sites and nested observation sequences\nappear in each panel. Blank areas have no test site.",
              size=9.6,linespacing=1.5,transform=note.transAxes)
    save(fig,"world-observed-errors.png")


def interpolate_world(lat,lon):
    z=np.load(HERE/"world-geometry.npz")
    grid=z["radius_km"][1]
    extended=np.concatenate((grid[:,-1:],grid,grid[:,:1]),axis=1)
    return RegularGridInterpolator((z["lat"],np.r_[z["lon"][-1]-360,z["lon"],z["lon"][0]+360]),
            extended)(np.column_stack((np.clip(lat,z["lat"][0],z["lat"][-1]),lon)))


def summarize(err,area,cov,lat,lon):
    predicted=interpolate_world(lat,lon)
    rows=[]
    for i in range(len(err)):
        for k,n in enumerate(COUNTS):
            vals=err[i,:,k]
            rows.append(dict(case=i,latitude_deg=lat[i],longitude_deg=lon[i],n=n,sequences=len(vals),
                median_error_km=np.median(vals),p10_error_km=np.quantile(vals,.1),p90_error_km=np.quantile(vals,.9),
                median_area90_km2=np.median(area[i,:,k]),coverage90=cov[i,:,k].mean(),local_design_radius_km=predicted[i,k],
                sequences_better_than_one=int((vals<err[i,:,0]).sum()) if k else ""))
    with (HERE/"by-site.csv").open("w") as stream:
        out=csv.DictWriter(stream,fieldnames=rows[0]);out.writeheader();out.writerows(rows)
    stats=[]
    for k,n in enumerate(COUNTS):
        rho=spearmanr(np.median(err[:,:,k],axis=1),predicted[:,k]).statistic
        stats.append(dict(n=n,p10_median_p90_error_km=np.quantile(err[:,:,k],[.1,.5,.9]).tolist(),
            covered90=cov[:,:,k].mean(),median_area_km2=np.median(area[:,:,k]),
            fraction_error_better_than_previous=float(np.mean(err[:,:,k]<err[:,:,k-1])) if k else None,
            fraction_error_better_than_one=float(np.mean(err[:,:,k]<err[:,:,0])) if k else None,
            site_median_error_vs_local_geometry_spearman=float(rho),
            p10_median_p90_of_site_median_error_km=np.quantile(np.median(err[:,:,k],axis=1),[.1,.5,.9]).tolist()))
    info=dict(sites=len(err),sequences_per_site=err.shape[1],results=stats)
    (HERE/"empirical-summary.json").write_text(json.dumps(info,indent=2)+"\n")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--geometry-only",action="store_true")
    args=parser.parse_args()
    geometry_plot()
    if args.geometry_only:
        return
    with np.load(STUDY/"sky/sequences.npz") as z:
        lat,lon=z["true_site_lat_deg"],z["true_site_lon_deg"]
    err,area,cov=load_records()
    stats_plot(err,area,cov)
    empirical_maps(err,lat,lon)
    summarize(err,area,cov,lat,lon)


if __name__ == "__main__":
    main()
