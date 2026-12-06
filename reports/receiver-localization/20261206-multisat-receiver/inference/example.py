"""Visualize the first pre-existing simulation site and sequence on the global grid."""
import csv
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.ticker import MaxNLocator, FuncFormatter
from run import Globe, ROOT, EARLIER, state_rows, evaluate, NOBS

def main():
    c=0
    s=np.load(ROOT/'sky/sequences.npz'); no=np.load(ROOT/'noise/noise.npz')
    t=(s['time_ns'][c]-s['time_ns'][c,0])*1e-9
    g,h=s['true_range_rate_mps'][c],s['true_range_accel_mps2'][c]
    d=no['shared_drift_mps2'][c]
    y=np.column_stack((g+no['shared_bias_mps'][c]+d*t,h+d))+no['eps'][c]-no['calibration_centered_errors'].mean(axis=0)
    donors=np.genfromtxt(EARLIER/'global256/development-state-errors-rtn.csv',delimiter=',',skip_header=1,usecols=range(2,8))
    states=state_rows(s['measured_p'][c],s['measured_v'][c],y,t,donors)
    grid,areas=Globe(.25).candidates(states)
    ll=evaluate(grid,states,np.ascontiguousarray(no['sample_covariance']),299.792458,5.,False)
    u=grid[:,3:]; lat=np.degrees(np.arcsin(u[:,2]))
    lon=np.degrees(np.arctan2(u[:,1],u[:,0]))
    true_lat=s['true_site_lat_deg'][c]; true_lon=s['true_site_lon_deg'][c]
    def unwrap(x):return true_lon+(x-true_lon+180)%360-180
    lon=unwrap(lon)
    with (ROOT/'inference/repeat0.csv').open() as f:
        rows=[r for r in csv.DictReader(f) if int(r['case'])==c]
    fig,axs=plt.subplots(1,5,figsize=(15,3.9))
    fig.subplots_adjust(left=.038,right=.99,bottom=.28,top=.76,wspace=.27)
    colors=['#e4edf2','#90c6c4','#126b70']
    for i,(ax,n,row) in enumerate(zip(axs,NOBS,rows,strict=True)):
        z=ll[:,i]; mask=np.isfinite(z); x=lon[mask]; yy=lat[mask]; z=z[mask]
        weights=areas[mask]*np.exp(z-z.max())
        order=np.argsort(-z); cumulative=np.cumsum(weights[order])/weights.sum()
        cut=np.array([z[order[np.searchsorted(cumulative,p)]] for p in (.99,.9,.5)])
        xhat=unwrap(float(row['estimate_lon_deg'])); yhat=float(row['estimate_lat_deg'])
        relevant=z>=cut[0]
        xx=np.r_[x[relevant],true_lon,xhat]; yall=np.r_[yy[relevant],true_lat,yhat]
        xmin,xmax=xx.min()-.3,xx.max()+.3; ymin,ymax=yall.min()-.3,yall.max()+.3
        wx=(xmax-xmin)*.06; wy=(ymax-ymin)*.06
        # Paint exact rectangular cells to avoid overstating a tiny credible island.
        xs=np.arange(x[relevant].min(),x[relevant].max()+.2,.25)
        ys=np.arange(yy[relevant].min(),yy[relevant].max()+.2,.25)
        from matplotlib.colors import ListedColormap
        field=np.full((len(ys),len(xs)),np.nan)
        ix=np.rint((x[relevant]-xs[0])/.25).astype(int)
        iy=np.rint((yy[relevant]-ys[0])/.25).astype(int)
        field[iy,ix]=np.sum(z[relevant,None]>=cut[None,:],axis=1)
        ax.pcolormesh(xs,ys,field,shading='nearest',vmin=1,vmax=3,cmap=ListedColormap(colors))
        ax.scatter(true_lon,true_lat,s=65,c='#f7bb37',edgecolor='#25221c',marker='*',zorder=4)
        ax.scatter(xhat,yhat,s=34,c='#922b42',marker='x',linewidth=1.8,zorder=5)
        ax.set(xlim=(xmin-wx,xmax+wx),ylim=(ymin-wy,ymax+wy),aspect=1/max(.2,np.cos(np.radians(true_lat))))
        ax.set_title(f'{n} satellite'+('s' if n>1 else '')+f'\n{float(row["error_km"]):,.0f} km error',fontsize=12)
        ax.xaxis.set_major_locator(MaxNLocator(3));ax.yaxis.set_major_locator(MaxNLocator(3))
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v,_:f'{abs((v+180)%360-180):g}°'+('E' if (v+180)%360-180>=0 else 'W')))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v,_:f'{abs(v):g}°'+('N' if v>=0 else 'S')))
        ax.tick_params(labelsize=8);ax.grid(alpha=.15)
    fig.suptitle('How one receiver solution changes as new satellites enter the fit',fontsize=19,weight='bold')
    handles=[Line2D([],[],color=z,lw=7,label=p) for z,p in zip(colors,('99% region','90% region','50% region'))]
    handles.extend([Line2D([],[],marker='*',mec='#25221c',mfc='#f7bb37',linestyle='',markersize=10,label='True receiver'),
                    Line2D([],[],marker='x',color='#922b42',linestyle='',label='RF point estimate')])
    fig.legend(handles=handles,ncol=5,loc='lower center',bbox_to_anchor=(.5,.08),frameon=False)
    fig.text(.5,.029,'First simulation site and sequence. Each panel zooms to its own 99% region and the two points.',ha='center',fontsize=10)
    fig.savefig(ROOT/'figures/one-receiver.png',dpi=170,bbox_inches='tight')
    plt.close(fig)
if __name__=='__main__': main()
