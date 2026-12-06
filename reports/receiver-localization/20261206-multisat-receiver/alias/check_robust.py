"""Check the native likelihood against an independent Gaussian solve and exact invariants."""
from pathlib import Path
import sys
import numpy as np
from scipy.special import ndtr

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_robust import LIB, data, surface


def check():
    t,obs,scale,df,states,weights,top,cov=data()
    i,n=8,8
    lat,lon=np.array([38.,-32.,80.]),np.array([-110.,62.,120.])
    r,u=surface(lat,lon)
    p=top[i,:n,0,:3]
    v=top[i,:n,0,3:6]
    a=top[i,:n,0,6:9]
    values=np.ascontiguousarray(obs[i,:n])
    times=np.ascontiguousarray(t[i,:n])
    def calc(mode,bank,w,y,bias_precision=0.):
        res=np.empty(len(r))
        LIB(len(r),n,bank.shape[1],mode,35,df,bias_precision,scale,r,u,
            np.ascontiguousarray(bank),np.ascontiguousarray(w),times,np.ascontiguousarray(y),res)
        return res
    one=top[i,:n]
    w=np.ones((n,1))
    bounded_precision=1 / 299.792458**2
    exact={0.:[],bounded_precision:[]}
    precision=np.linalg.inv(scale)
    for rr,uu in zip(r,u,strict=True):
        sep=p-rr
        d=np.linalg.norm(sep,axis=1)
        g=np.sum(sep*v,axis=1)/d
        h=np.sum(sep*a+v*v,axis=1)/d-g*g/d
        design=np.zeros((n,2,2))
        design[:,0,0]=1
        design[:,0,1]=times
        design[:,1,1]=1
        innovation=values-np.column_stack((g,h))
        h0=np.einsum("nij,ik,nk->j",design,precision,innovation)
        log_vis=np.log(.001+.999*ndtr(sep@uu/5000.)).sum()
        for intercept_precision in exact:
            prior=np.diag([intercept_precision,.04])
            normal=prior+np.einsum("nij,ik,nkl->jl",design,precision,design)
            beta=np.linalg.solve(normal,h0)
            left=innovation-design@beta
            score=log_vis-.5*np.einsum("ni,ij,nj",left,precision,left)-.5*beta@prior@beta
            exact[intercept_precision].append(score)
    for intercept_precision,scores in exact.items():
        np.testing.assert_allclose(calc(0,one,w,values,intercept_precision),scores,rtol=1e-12)
    banks=np.repeat(one,2,axis=1)
    probs=np.tile([.3,.7],(n,1))
    for mode in (0,1):
        baseline=calc(mode,one,w,values)
        np.testing.assert_allclose(baseline,calc(mode,banks,probs,values),atol=1e-9,rtol=0)
        np.testing.assert_allclose(baseline,calc(mode,one,w,values+[3100.,0.]),atol=1e-9,rtol=0)
    print("Gaussian score agrees with analytic nuisance solve. Both likelihoods reproduce duplicate branches and unknown-bias invariance.")


if __name__=="__main__":
    check()
