"""Finite-difference and surface-area checks without a measured receiver or orbit."""
import numpy as np
from map_receiver import Grid, accel, geometry, hpd, surface


def main():
    r,_=surface([7,32,-12],[10,-15,37])
    p=np.array([6874000.,350000.,650000.])
    v=np.array([-300.,7300.,1200.])
    a=accel(p,v)
    g,h,gp,gv,hp,hv=geometry(r,p,v,a)
    t=.05
    dist=lambda dt: np.linalg.norm(p+v*dt+.5*a*dt**2-r,axis=1)
    np.testing.assert_allclose((dist(t)-dist(-t))/(2*t),g,atol=.003,rtol=0)
    np.testing.assert_allclose((dist(t)-2*dist(0.)+dist(-t))/t**2,h,atol=.0001,rtol=0)
    for axis in range(3):
        e=np.eye(3)[axis]
        for dp,dv,delta,q,s in ((e,0.,1.,gp,hp),(0.,e,.1,gv,hv)):
            def value(i):
                pp=p+dp*i
                vv=v+dv*i
                return np.array(geometry(r,pp,vv,accel(pp,vv))[:2])
            jac=(value(delta)-value(-delta))/(2*delta)
            np.testing.assert_allclose(jac,[q[:,axis],s[:,axis]],rtol=1e-5,atol=2e-10)
    grid=Grid(2.)
    np.testing.assert_allclose(grid.area.sum(),510065622,atol=2,rtol=0)
    prior,stats=hpd(grid,np.ones(len(grid.area)))
    np.testing.assert_allclose((prior*grid.area).sum(),1.)
    np.testing.assert_allclose(stats["area90_km2"],.9*grid.area.sum())
    print("Analytic surface area, HPD integration, both range derivatives and all 12 state sensitivities passed.")


if __name__=="__main__": main()
