"""Show how sharply the RF joint profile favors its optimum over the box center."""
import json
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from box_modes import BOX,HERE,NS,read,write,data
from run_robust import LIB,surface

def main():
    rows=read(HERE/'box-modes.csv')
    source={(int(r['case']),int(r['repeat']),int(r['n']),r['method']):r for r in rows}
    with np.load(BOX/'boxes.npz') as z:
        lats,lons=z['center_lat'],z['center_lon']
    all_scores=[]
    for repeat in range(8):
        times,obs,scatter,df,_,_,top,cov=data(repeat,True)
        centers,normals=surface(lats[repeat],lons[repeat])
        for i in range(256):
            for n in NS:
                for name,mode,scale in [('student-mode',1,scatter),('gaussian-mode',0,cov)]:
                    center_score=np.empty(1)
                    LIB(1,n,1,mode,25,df,1/299.792458**2,scale,centers[i],normals[i],
                        top[i,:n],np.ones(n),times[i,:n],obs[i,:n],center_score)
                    r=source[i,repeat,n,name]
                    gain=float(r['score'])-center_score[0]
                    assert gain>-5e-8,(r,gain)
                    all_scores.append(dict(case=i,repeat=repeat,n=n,method=name,peak_minus_center_log_score=gain))
    write(HERE/'peak-over-center.csv',all_scores)
    summary=json.loads((HERE/'box-modes-summary.json').read_text())
    ratios={}
    for n in NS:
        ratios[n]={}
        for m in ('student-mode','gaussian-mode'):
            gains=[r['peak_minus_center_log_score'] for r in all_scores if r['n']==n and r['method']==m]
            ratios[n][m]=np.exp(np.quantile(gains,[.1,.5,.9])).tolist()
    (HERE/'peak-over-center.json').write_text(json.dumps(ratios,indent=2)+'\n')
    colors=['#365869','#197e79','#bc6544']
    fig,axs=plt.subplots(1,3,figsize=(13,4.6))
    x=np.arange(5)
    for k,name in enumerate(('gaussian-mode','student-mode')):
        label=['Gaussian point fit','Student point fit'][k]
        curve=summary[name]
        for ax,key in zip(axs[:2],('median_km','fraction_boundary')):
            values=[curve[str(n)][key] for n in NS]
            ax.plot(x,np.array(values)*(100 if key=='fraction_boundary' else 1),'-o',color=colors[k],label=label)
        axs[2].plot(x,[ratios[n][name][1] for n in NS],'-o',color=colors[k],label=label)
    axs[0].axhline(summary['center']['median_km'],ls='--',color=colors[2],label='Box center')
    axs[0].set_title('Actual error of best-fitting point');axs[0].set_ylabel('Median position error (km)')
    axs[1].set_title('How often the fit picks an edge');axs[1].set_ylabel('Sequences at a boundary (%)')
    axs[1].set_ylim(0,104)
    axs[2].set_title('Peak score relative to center');axs[2].set_ylabel('Median profile density ratio (×)')
    axs[2].axhline(1,color='#888888',ls=':')
    axs[0].legend(frameon=False,fontsize=9)
    for ax in axs:
        ax.grid(axis='y',alpha=.25);ax.set_xticks(x,NS);ax.set_xlabel('Distinct satellites')
        ax.spines[['right','top']].set_visible(False)
    fig.suptitle('Choosing the strongest RF fit inside a 50 × 50 km box',weight='bold',fontsize=17,y=.97)
    fig.subplots_adjust(left=.07,right=.985,bottom=.15,top=.77,wspace=.39)
    fig.savefig(HERE/'box-modes.png',dpi=170,bbox_inches='tight')
    plt.close(fig)
    print(ratios)
if __name__=='__main__':main()
