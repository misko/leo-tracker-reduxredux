"""Independent dense physical-clock quadrature and paired geographic refinement audit."""
import csv
import json
from types import SimpleNamespace

import numpy as np
from study import BOX,HERE,NOBS,coords,load,marginal

def read_csv(name):
    with (HERE/name).open() as handle:
        return {(int(r['repeat']),int(r['case']),int(r['n'])):r for r in csv.DictReader(handle)}

def exact(surface,pos,vel,acc,y,scatter,df,t):
    # Deliberately form the 2x2 Mahalanobis kernel directly in physical clock units.
    # The wider and finer clock mesh is independent of all quadrature used for output.
    b=np.linspace(-8*299.792458,8*299.792458,701)
    d=np.linspace(-40,40,321)
    sb,sd=b[1]-b[0],d[1]-d[0]
    B,D=np.meshgrid(b,d,indexing='ij')
    f=np.exp(-.5*((B/299.792458)**2+(D/5.)**2))
    f[[0,-1]]*=.5;f[:,[0,-1]]*=.5
    inverse=np.linalg.inv(scatter)
    out=[]
    for j,(p,v,a,(rate,slope)) in enumerate(zip(pos,vel,acc,y,strict=True)):
        rho=p-surface[:3];dist=np.linalg.norm(rho);direction=rho/dist
        radial=direction@v;perp=v-radial*direction
        acceleration=direction@a+perp@perp/dist
        e=rate-radial-B-D*t[j];z=slope-acceleration-D
        q=inverse[0,0]*e*e+2*inverse[0,1]*e*z+inverse[1,1]*z*z
        f*=(1+q/df)**(-.5*(df+2))
        if j+1 in NOBS: out.append(np.log(f.sum()*sb*sd))
    return np.array(out)

def main():
    with np.load(BOX/'boxes.npz') as ar: box=dict(ar)
    opts=SimpleNamespace(**json.loads((HERE/'estimates.json').read_text())['options'])
    diff=[]
    for rep,case in ((0,0),(1,31),(2,62),(3,93),(4,124),(5,155),(6,186),(7,217)):
        P,V,A,T,Y,S,nu,_,_=load(rep);p,v,a,t,y=P[case],V[case],A[case],T[case],Y[case]
        for e,n in ((0.,0.),(24.75,-24.75)):
            grid=coords(box['center_lat'][rep,case],box['center_lon'][rep,case],[e],[n])
            val=marginal(grid,p,v,a,y,S,nu,t,opts)[0]
            reference=exact(grid[0],p,v,a,y,S,nu,t)
            diff.extend(np.abs(val-reference))
    primary=read_csv('estimates.csv');fine=read_csv('refined.csv')
    delta=[];area=[];agree=[]
    for key,r in fine.items():
        orig=primary[key]
        delta.append(float(np.hypot(float(orig['estimate_east_km'])-float(r['estimate_east_km']),
                                  float(orig['estimate_north_km'])-float(r['estimate_north_km']))))
        area.append(abs(float(orig['area90_km2'])/float(r['area90_km2'])-1))
        agree.append(int(orig['covered90']==r['covered90']))
    out=dict(exact_integral_values=len(diff),absolute_log_marginal_error_p50_p90_max=np.percentile(diff,[50,90,100]).tolist(),
        refined_prefixes=len(delta),refined_point_displacement_km_p50_p90_max=np.percentile(delta,[50,90,100]).tolist(),
        refined_fractional_area_difference_p50_p90_max=np.percentile(area,[50,90,100]).tolist(),
        coverage_agreements=sum(agree))
    (HERE/'validation.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out))
if __name__=='__main__':main()
