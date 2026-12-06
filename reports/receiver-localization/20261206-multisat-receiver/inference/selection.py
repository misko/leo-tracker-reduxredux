"""Sensitivity to knowing the simulator's idealized uniform-emitter selection rule."""
import csv
import json
import numpy as np
from scipy.interpolate import RegularGridInterpolator
from run import Globe,ROOT,EARLIER,NOBS,state_rows,evaluate,surface,error_km

def main():
    s=np.load(ROOT/'sky/sequences.npz')
    noise=np.load(ROOT/'noise/noise.npz')
    catalog=np.load(EARLIER/'global256/visible-counts.npz')
    models={}
    for t,g,pol in zip(catalog['time_ns'],catalog['counts'],catalog['poles'],strict=True):
        vals=np.vstack((np.full(g.shape[1],pol[0]),g,np.full(g.shape[1],pol[1])))
        models[t]=RegularGridInterpolator((np.r_[-90,catalog['lat'],90],np.r_[catalog['lon'][-1]-360,catalog['lon'],catalog['lon'][0]+360]),
                                         np.column_stack((vals[:,-1],vals,vals[:,0])))
    donors=np.genfromtxt(EARLIER/'global256/development-state-errors-rtn.csv',delimiter=',',skip_header=1,usecols=range(2,8))
    globe=Globe(.25);rf=np.ascontiguousarray(noise['sample_covariance'])
    out=[];checks=[]
    for i in range(256):
        t=(s['time_ns'][i]-s['time_ns'][i,0])*1e-9
        d=noise['shared_drift_mps2'][i]
        y=np.column_stack((s['true_range_rate_mps'][i]+noise['shared_bias_mps'][i]+d*t,s['true_range_accel_mps2'][i]+d))
        y+=noise['eps'][i]-noise['calibration_centered_errors'].mean(0)
        states=state_rows(s['measured_p'][i],s['measured_v'][i],y,t,donors)
        grid,area=globe.candidates(states);ll=evaluate(grid,states,rf,299.792458,5.,False)
        u=grid[:,3:]; lat=np.degrees(np.arcsin(u[:,2]));lon=np.degrees(np.arctan2(u[:,1],u[:,0]))
        count_at=models[s['time_ns'][i,0]]
        count=count_at(np.column_stack((lat,lon)))
        # All prior emitters are assumed still visible in this short frozen-count correction.
        corrected=ll.copy();den=np.zeros(len(count));j=0
        for k,n in enumerate(NOBS):
            while j<n:
                den+=np.log(count-j);j+=1
            corrected[:,k]-=den
        truth_ll=s['true_site_lat_deg'][i],s['true_site_lon_deg'][i]
        true=surface(*truth_ll)[3:]
        actual=s['eligible_unselected_count'][i]
        checks.extend(((count_at([truth_ll])[0]-np.arange(16))/actual-1).tolist())
        for k,n in enumerate(NOBS):
            result=dict(case=i,n=n)
            for model,x in [('rf_only',ll[:,k]),('catalog_density',corrected[:,k])]:
                w=area*np.exp(x-x.max());v=w@u;v/=np.linalg.norm(v)
                result[model+'_error_km']=error_km(np.degrees(np.arcsin(v[2])),np.degrees(np.arctan2(v[1],v[0])),true)
            out.append(result)
    with (ROOT/'inference/selection.csv').open('w') as f:
        wr=csv.DictWriter(f,fieldnames=out[0]);wr.writeheader();wr.writerows(out)
    summary={n:{method:np.percentile([r[method+'_error_km'] for r in out if r['n']==n],[50,90]).tolist() for method in ('rf_only','catalog_density')} for n in NOBS}
    summary['absolute_fractional_count_error_p50_p90_max']=np.percentile(np.abs(checks),[50,90,100]).tolist()
    (ROOT/'inference/selection.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(summary)
if __name__=='__main__': main()
