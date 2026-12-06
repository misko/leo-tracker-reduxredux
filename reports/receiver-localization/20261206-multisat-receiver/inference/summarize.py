import csv
import json
from pathlib import Path
import numpy as np
from run import NOBS, error_km, surface

here=Path(__file__).resolve().parent
def read(path):
    with path.open() as handle:
        return list(csv.DictReader(handle))
def write(path,rows):
    with path.open('w') as handle:
        writer=csv.DictWriter(handle,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
def array(rows,key):
    return np.array([float(r[key]) for r in rows])

primary=[]
for i in range(8):
    rows=read(here/f'repeat{i}.csv')
    assert len(rows)==1280
    primary.extend(rows)
controls=read(here/'controls.csv')
assert len(controls)==3840
write(here/'prefixes.csv',primary+controls)
result={}
def stats(rows):
    e=array(rows,'error_km'); a=array(rows,'area90_km2')
    return dict(count=len(e),error_p10_p50_p90_km=np.percentile(e,[10,50,90]).tolist(),
                within_10_50_100_km=[float(np.mean(e<=k)) for k in [10,50,100]],
                coverage90=np.mean(array(rows,'covered90')),median_area90_km2=np.median(a),
                median_equal_area_radius90_km=np.median(np.sqrt(a/np.pi)),
                mode_p50_p90_km=np.percentile(array(rows,'mode_error_km'),[50,90]).tolist())
for label,rows in [('all',primary),('shared-clock',primary[:1280])]+[(k,[r for r in controls if r['method']==k]) for k in ['known-clock','broad-clock','visibility-only']]:
    result[label]={n:stats([r for r in rows if int(r['n'])==n]) for n in NOBS}
errors=np.array([float(r['error_km']) for r in primary]).reshape(8,256,5)
area=np.array([float(r['area90_km2']) for r in primary]).reshape(8,256,5)
per_site=[]
for i in range(256):
    for j,n in enumerate(NOBS):
        e=errors[:,i,j]; row=primary[i*5+j]
        per_site.append(dict(case=i,n=n,latitude=row['true_lat_deg'],longitude=row['true_lon_deg'],
            sequences=len(e),median_error_km=np.median(e),p90_error_km=np.quantile(e,.9),
            fraction_within100_km=np.mean(e<=100),median_area90_km2=np.median(area[:,i,j])))
write(here/'sites.csv',per_site)
result['paired']=dict(fraction_error_smaller_vs_previous=(np.diff(errors,axis=2)<0).mean(axis=(0,1)).tolist(),
    sites_with_lower_median_16_vs_1=int(np.sum(np.median(errors[:,:,4],axis=0)<np.median(errors[:,:,0],axis=0))),
    fraction_sequences_improved_16_vs_1=float(np.mean(errors[:,:,4]<errors[:,:,0])))
fine=read(here/'resolution.csv')
step_dist=[]
ratio=[]
cover=[]
for f,c in zip(fine,primary[:len(fine)],strict=True):
    assert (f['case'],f['n'])==(c['case'],c['n'])
    step_dist.append(error_km(float(f['estimate_lat_deg']),float(f['estimate_lon_deg']),
                              surface(float(c['estimate_lat_deg']),float(c['estimate_lon_deg']))[3:]))
    ratio.append(float(f['area90_km2'])/float(c['area90_km2']))
    cover.append(f['covered90']==c['covered90'])
result['grid']=dict(compared=len(fine),displacement_p50_p90_max_km=np.percentile(step_dist,[50,90,100]).tolist(),
                    area_ratio_p10_p90=np.percentile(ratio,[10,90]).tolist(),coverage_agrees=int(sum(cover)))
(here/'statistics.json').write_text(json.dumps(result,indent=2)+'\n')
for n,s in result['all'].items(): print(n,s)
print(result['paired'],result['grid'])
