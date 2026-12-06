"""Verify state and surface derivatives at all noiseless roots and stress-test branch linearization."""
import csv
import json
import sys
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "analytic")]
from map_receiver import ROT, MU, accel, geometry
from solve import AXES, candidates


def tangent_basis(r):
    up = r / AXES**2
    up = up / np.linalg.norm(up)
    east = np.array([-up[1], up[0], 0.0])
    if np.linalg.norm(east) == 0:
        east = np.array([0.,1.,0.])
    east /= np.linalg.norm(east)
    return np.column_stack((east, np.cross(up, east)))


def surface_step(r, basis, en):
    point = r + np.asarray(en) @ basis.T
    return point / np.linalg.norm(point / AXES, axis=-1, keepdims=True)


def f(r,p,v,a):
    q = p-r
    rho = np.linalg.norm(q,axis=-1)
    u = q/rho[...,None]
    g = u@v
    w = v-g[...,None]*u
    return np.stack((g, u@a+np.sum(w*w,axis=-1)/rho),axis=-1)


def jacobians(r,p,v,a):
    basis = tangent_basis(r)
    q = p-r
    rho = np.linalg.norm(q)
    u = q/rho
    tangent = np.eye(3)-np.outer(u,u)
    g = u@v
    w = tangent@v
    D = w/rho
    E = tangent@a/rho - (2*g*w + (w@w)*u)/rho**2
    ap = MU*(3*np.outer(p,p)/(p@p)-np.eye(3))/np.linalg.norm(p)**3-ROT@ROT
    av = -2*ROT
    H = np.array([np.r_[D,u],np.r_[E+u@ap,2*D+u@av]])
    G = -np.stack((D,E))@basis
    return H, G, basis


def check_diff(r,p,v,a):
    H,G,basis = jacobians(r,p,v,a)
    _,_,gp,gv,hp,hv = geometry(r[None,:],p,v,a)
    model_H = np.array([np.r_[gp[0],gv[0]],np.r_[hp[0],hv[0]]])
    np.testing.assert_allclose(H,model_H,rtol=1e-11,atol=1e-15)
    state = np.r_[p,v]
    reference = accel(p,v)
    def moved(state):
        pos,vel = state[:3],state[3:]
        return f(r,pos,vel,a+(accel(pos,vel)-reference))
    fdH = np.zeros_like(H)
    for k,step in enumerate([.5]*3+[.125]*3):
        ds = np.eye(6)[k]*step
        fdH[:,k] = (moved(state+ds)-moved(state-ds))/(2*step)
    fdG = np.zeros_like(G)
    for k in range(2):
        en = np.eye(2)[k]
        fdG[:,k] = (f(surface_step(r,basis,en),p,v,a)-f(surface_step(r,basis,-en),p,v,a))/2
    np.testing.assert_allclose(H,fdH,rtol=3e-6,atol=1e-10)
    np.testing.assert_allclose(G,fdG,rtol=3e-6,atol=1e-10)
    return H,G,basis


def main():
    with (ROOT/"global256/noise-per-spacecraft.csv").open() as file:
        donors = [row for row in csv.DictReader(file) if row["split"]=="calibration"]
    values = [[float(row[col]) for col in ("rate_error_mps","accel_error_mps2")] for row in donors]
    cov = np.cov(values,rowvar=False)
    assert len(donors)==66
    L = np.linalg.cholesky(cov)
    angles = np.arange(16)*np.pi/8
    circle = np.array([np.cos(angles),np.sin(angles)])
    rows = []
    with np.load(ROOT/"global256/orbits.npz") as orbits:
        for case in orbits["case"]:
            p,v,a,g,h = [orbits[key][case] for key in ("true_p","true_v","true_a","true_range_rate_mps","true_range_accel_mps2")]
            for k,r in enumerate(candidates(p,v,a,g,h)):
                H,G,basis = check_diff(r,p,v,a)
                white_G = np.linalg.solve(L,G)
                s = np.linalg.svd(white_G,compute_uv=False)
                row = dict(case=int(case),branch=k,minor_km=1/s[0]/1000,major_km=1/s[1]/1000)
                for factor in (.001,.01,.1,1.):
                    dy = L@circle*factor
                    step = np.linalg.solve(G,dy).T
                    test = surface_step(r,basis,step)
                    actual = f(test,p,v,a)-f(r,p,v,a)
                    nonlinear = np.linalg.solve(L,actual.T-dy)
                    row[f"max_remainder_{factor:g}"] = np.linalg.norm(nonlinear,axis=0).max()/factor
                    row[f"visible_all_{factor:g}"] = int(np.all(np.sum((p-test)*test/AXES**2,axis=1)>=0))
                rows.append(row)
    with (OUT/"branches.csv").open("w") as file:
        writer=csv.DictWriter(file,fieldnames=rows[0]); writer.writeheader();writer.writerows(rows)
    summary={"geometries":len({r["case"] for r in rows}),"branches":len(rows),"donor_covariance":cov.tolist()}
    for factor in (.001,.01,.1,1.):
        remainder=np.array([r[f"max_remainder_{factor:g}"] for r in rows])
        summary[f"factor_{factor:g}"]={"p50_max_fractional_remainder":float(np.median(remainder)),
            "p90_max_fractional_remainder":float(np.quantile(remainder,.9)),
            "nonlinear_above_10pct":int(np.sum(remainder>.1)),
            "crosses_horizon":sum(not r[f"visible_all_{factor:g}"] for r in rows)}
    (OUT/"verification.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
