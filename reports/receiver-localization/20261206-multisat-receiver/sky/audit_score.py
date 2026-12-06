"""Independently verify score.cpp against dense Gaussian covariance and full-Earth support."""
import ctypes as ct
import pathlib
import numpy as np
from scipy.special import log_ndtr
from scipy.linalg import block_diag
from numpy.ctypeslib import ndpointer
root=pathlib.Path(__file__).resolve().parent.parent
native=ct.CDLL(str(root/'inference/score.so')).score
ptr=ndpointer(dtype=np.float64,flags='C_CONTIGUOUS')
native.argtypes=[ct.c_int,ptr,ptr,ptr,ct.c_double,ct.c_double,ct.c_bool,ptr]
native.restype=None
sky=np.load(root/'sky/sequences.npz')
noise=np.load(root/'noise/noise.npz')
om=np.array([0,0,7.292115e-5])
def gravit(p,v):
    return -3.986004418e14*p/np.linalg.norm(p)**3-2*np.cross(om,v)-np.cross(om,np.cross(om,p))
def obs(p,v,site):
    vec=p-site;D=np.linalg.norm(vec);u=vec/D
    dot=u@v
    return np.array([dot,u@gravit(p,v)+(v@v-dot**2)/D])
def jac(fun,x,step):
    return np.column_stack([(fun(x+b)-fun(x-b))/(2*h) for b,h in zip(np.diag(step),step)])
counts=0;maxerr=0.;vise=0;shadow=0;maxref=0
for index in (0,11,98,179,182,243):
    lat,lon=np.deg2rad((sky['true_site_lat_deg'][index],sky['true_site_lon_deg'][index]))
    sites=[]
    for dx,dy in ((0,0),(.001,-.001),(.014,.003),(-.03,.017),(.3,.1),(-.7,.28)):
        phi=lat+dx;lam=lon+dy
        R=6378137/np.sqrt(1-.0066943799901413165*np.sin(phi)**2)
        up=np.array([np.cos(phi)*np.cos(lam),np.cos(phi)*np.sin(lam),np.sin(phi)])
        rr=up*R*np.array([1,1,1-.0066943799901413165]);sites.append([*rr,*up])
    sites=np.array(sites)
    records=np.empty((16,57))
    # anisotropic correlated covariance also exercises off-diagonal terms of the update
    rng=np.random.default_rng(215+index)
    for k in range(16):
        p,v=[sky[f'measured_{key}'][index,k] for key in ('p','v')];a=gravit(p,v)
        L=rng.normal(size=(6,6))*np.array([1700,3300,6500,4,3,6])[:,None]
        da=jac(lambda s:gravit(s,v),p,np.array([1.,1.,1.]))
        tm=(sky['time_ns'][index,k]-sky['time_ns'][index,0])/1e9
        g=sky['true_range_rate_mps'][index,k]+noise['eps'][index,k,0]+noise['shared_bias_mps'][index]+tm*noise['shared_drift_mps2'][index]
        h=sky['true_range_accel_mps2'][index,k]+noise['eps'][index,k,1]+noise['shared_drift_mps2'][index]
        records[k]=[*p,*v,*a,g,h,tm,*L.ravel(),*da.ravel()]
    scatter=np.ascontiguousarray(noise['t_scale'])
    # A calibrated scatter is positive-definite; the algebra holds for either scatter or covariance.
    for sb,sd in ((299.792458,5.),(20.,.9)):
        score=np.empty((len(sites),5));vis=np.empty_like(score)
        native(len(sites),sites,records,scatter,sb,sd,False,score)
        native(len(sites),sites,records,scatter,sb,sd,True,vis)
        for j,site in enumerate(sites):
            covariances=[]; residuals=[];designs=[]; visibility=0.;bad=False
            for k,rec in enumerate(records):
                p,v=rec[:3],rec[3:6];L=rec[12:48].reshape(6,6)
                J=jac(lambda x:obs(x[:3],x[3:],site[:3]),np.r_[p,v],[1.,1.,1.,.01,.01,.01])
                pos_var=np.sum((site[3:]@L[:3])**2)
                z=site[3:]@(p-site[:3])/np.sqrt(500.**2+pos_var)
                bad|=z< -10
                visibility+=log_ndtr(z)
                JL=J@L;covariances.append(scatter+JL@JL.T)
                residuals.extend(rec[9:11]-obs(p,v,site[:3]))
                designs.extend([[1.,rec[11]],[0.,1.]])
                if k+1 not in (1,2,4,8,16):continue
                b=(k+1).bit_length()-1
                if bad:
                    assert score[j,b]==-np.inf and vis[j,b]==-np.inf;shadow+=1
                    continue
                X=np.asarray(designs); e=np.array(residuals)
                K=block_diag(*covariances)+X@np.diag([sb**2,sd**2])@X.T
                independent=visibility-.5*(e@np.linalg.solve(K,e)+np.linalg.slogdet(K)[1])+np.log(sb*sd)
                counts+=1
                maxerr=max(maxerr,abs(independent-score[j,b]));vise=max(vise,abs(visibility-vis[j,b]));maxref=max(maxref,abs(independent))
print('finite checks',counts,'truncated',shadow,'maximum absolute log score disagreement',maxerr,'visibility log disagreement',vise,'reference max',maxref)
assert maxerr<1e-5 and vise<1e-8
# Cross-check the first-observation geographic pruning against a complete
# coarser Earth grid using actual run.py states, including an exact area check.
import sys
sys.path.insert(0,str(root/'inference'))
from run import Globe, state_rows, evaluate, A, E2
globe=Globe(.5)
global_grid=globe.grid.reshape(-1,6)
global_area=globe.area.ravel()
ecc=np.sqrt(E2)
analytic_area=2*np.pi*A**2*(1+(1-E2)*np.arctanh(ecc)/ecc)/1e6
absolute_area_error=abs(analytic_area-global_area.sum())
assert absolute_area_error<.000001
earlier=root.parent/'20261206-single-second-receiver'
donors=np.genfromtxt(earlier/'global256/development-state-errors-rtn.csv',delimiter=',',skip_header=1,usecols=range(2,8))
pchecks=0
for index in (0,11,98,179,182,243):
    times=(sky['time_ns'][index]-sky['time_ns'][index,0])*1e-9
    x=state_rows(sky['measured_p'][index],sky['measured_v'][index],np.zeros((16,2)),times,donors)
    rf=np.ascontiguousarray(noise['sample_covariance'])
    subgrid,subarea=globe.candidates(x)
    # Each finite score belongs to an eligible grid point in the pruned search.
    full=evaluate(global_grid,x,rf,300.,5.,True)
    limited=evaluate(subgrid,x,rf,300.,5.,True)
    for col in range(5):
        complete=np.isfinite(full[:,col])
        limited_mask=np.isfinite(limited[:,col])
        np.testing.assert_array_equal(full[complete,col],limited[limited_mask,col])
        np.testing.assert_array_equal(global_area[complete],subarea[limited_mask])
        pchecks+=1
print('full-Earth vs pruned map comparisons',pchecks,'WGS84 area error (km2)',absolute_area_error)
