"""First simulated receiver with identical 50 km axes in each panel."""
from pathlib import Path
import csv
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm
from matplotlib.lines import Line2D
from matplotlib.ticker import FuncFormatter

root=Path(__file__).resolve().parent
a=np.load(root/'student/example.npz')
coords=a['grid_km']
with (root/'student/estimates.csv').open() as f:
    rows=[r for r in csv.DictReader(f) if r['repeat']=='0' and r['case']=='0']
fig,axs=plt.subplots(1,5,figsize=(14.2,5.4))
fig.subplots_adjust(left=.047,right=.989,bottom=.36,top=.74,wspace=.24)
fig.suptitle('What the RF measurements add inside one known box',size=20,weight='bold',y=.99)
fig.text(.5,.878,'First site and sequence  ·  each panel covers the same 50 × 50 km',ha='center',fontsize=12)
for k,(r,ax) in enumerate(zip(rows,axs,strict=True)):
    ll=a['logp'][:,:,k];w=np.exp(ll-ll.max());w/=w.mean()
    im=ax.imshow(w,origin='lower',extent=(-25,25,-25,25),cmap='viridis',norm=LogNorm(.0625,16),interpolation='nearest')
    ordered=np.sort(w.ravel())[::-1]
    levels=ordered[np.searchsorted(np.cumsum(ordered),np.array([.9,.5])*ordered.sum())]
    ax.contour(coords,coords,w,levels=levels,colors=['white','white'],linestyles=['-','--'],linewidths=[1,.8])
    ax.plot(0,0,marker='+',color='white',ms=10,mew=1.8)
    ax.plot(float(r['estimate_east_km']),float(r['estimate_north_km']),marker='o',color='#ed7046',mec='#382818',ms=6)
    ax.plot(a['truth_east_km'],a['truth_north_km'],marker='*',color='#f9d45a',mec='#242a32',ms=12,mew=.8)
    ax.set(title=f"{r['n']} satellite"+('s' if int(r['n'])!=1 else '')+f"\n{float(r['error_km']):.1f} km error",
           xlim=(-25,25),ylim=(-25,25),xticks=[-25,0,25],yticks=[-25,0,25],xlabel='East (km)')
    if k==0:ax.set_ylabel('North (km)')
    else:ax.set_yticklabels([])
items=[Line2D([],[],marker='+',color='#253d48',ls='',ms=10,label='Box center'),
       Line2D([],[],marker='*',mfc='#f9d45a',mec='#242a32',ls='',ms=12,label='True receiver'),
       Line2D([],[],marker='o',mfc='#ed7046',mec='#382818',ls='',ms=6,label='Posterior mean'),
       Line2D([],[],color='#3b6267',label='90% region'),Line2D([],[],color='#3b6267',ls='--',label='50% region')]
fig.legend(handles=items,loc='lower center',bbox_to_anchor=(.5,.16),ncol=5,frameon=False)
cb=fig.colorbar(im,cax=fig.add_axes([.26,.095,.48,.025]),orientation='horizontal',extend='both')
cb.set_ticks([.0625,.25,1,4,16]);cb.ax.xaxis.set_major_formatter(FuncFormatter(lambda x,_:f'{x:g}×'))
cb.set_label('Local probability density relative to the uniform starting box')
fig.savefig(root/'figures/one-box.png',dpi=160,bbox_inches='tight')
plt.close(fig)
