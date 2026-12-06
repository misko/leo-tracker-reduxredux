"""Exact range-rate / range-acceleration inversion for a stationary WGS84 receiver."""
import csv
import json
from pathlib import Path

import numpy as np
from numpy.polynomial import polynomial as poly

HERE = Path(__file__).resolve().parent
AXES = np.array([6378137.,6378137.,6378137.*(1.-1./298.257223563)])


def candidates(position, velocity, acceleration, rate, slope):
    """Above-horizon surface points. Times, state and range derivatives must share an ECEF epoch."""
    p,v,a = (np.asarray(vector,dtype=float) for vector in (position,velocity,acceleration))
    speed = np.linalg.norm(v)
    if not (speed > 0):
        raise ValueError("Velocity must define an axis")
    if abs(rate) > speed:
        return []
    forward = v/speed
    cosine = rate/speed
    sine = np.sqrt(max(0.,(1-cosine)*(1+cosine)))
    if sine == 0.:
        # A collapsed cone fixes direction directly. The nearer surface crossing sees the satellite.
        u = cosine*forward
        if not np.isclose(slope, a@u, atol=1.e-9,rtol=1.e-10):
            return []
        terms = [(u/AXES)@(u/AXES), -2*(p/AXES)@(u/AXES), (p/AXES)@(p/AXES)-1.]
        distances = np.roots(terms)
        return [p-d.real*u for d in distances if abs(d.imag)<1.e-6 and d.real>0 and ((p-d.real*u)/AXES**2)@u>=0]
    e1 = np.eye(3)[np.argmin(abs(forward))]
    e1 -= (e1@forward)*forward
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(forward,e1)
    k = (speed-rate)*(speed+rate)
    # t = tan(phi/2). U and D are (1+t²) times the LOS direction and denominator.
    U = np.stack([cosine*forward+sine*e1,2*sine*e2,cosine*forward-sine*e1])
    D = slope*np.array([1.,0.,1.])-U@a
    scaled = (D[:,None]*p-k*U)/AXES
    coef = sum(np.convolve(column,column) for column in scaled.T)-np.convolve(D,D)
    if np.max(abs(coef)) == 0.:
        raise ValueError("The surface equation leaves a continuum of directions")
    roots = poly.polyroots(coef/np.max(abs(coef)))
    # The half-angle chart omits pi. Checking it in the original equations also covers infinity.
    # Coalescing real roots may split into a complex conjugate pair at sqrt(machine precision).
    angles = [np.pi]+[2*np.arctan(root.real) for root in roots if abs(root.imag)<1.e-6*(1+abs(root.real))]
    result = []
    for phi in angles:
        u = cosine*forward+sine*(np.cos(phi)*e1+np.sin(phi)*e2)
        den = slope-a@u
        if den<=0: continue
        rho = k/den
        r = p-rho*u
        normal = r/AXES**2
        if abs((r/AXES)@(r/AXES)-1)>3.e-12 or normal@u<0: continue
        los=(p-r)/np.linalg.norm(p-r)
        g=los@v
        h=los@a+np.linalg.norm(v-g*los)**2/np.linalg.norm(p-r)
        if abs(rate-g)>1.e-7 or abs(slope-h)>1.e-7: continue
        if all(np.linalg.norm(r-other)>1.e-3 for other in result):
            result.append(r)
    return result


def replay():
    path=HERE.parent/"global256/orbits.npz"
    rows=[]
    with np.load(path) as states:
        for i in states["case"]:
            args=[states[key][i] for key in ("true_p","true_v","true_a","true_range_rate_mps","true_range_accel_mps2")]
            roots=candidates(*args)
            # The saved receiver enters only evaluation, after the roots and visibility checks.
            truth=states["true_site_ecef_m"][i]
            distances=sorted(np.linalg.norm(r-truth) for r in roots)
            rows.append(dict(case=int(i),visible_candidates=len(roots),nearest_m=distances[0] if distances else np.nan,
                next_chord_km=distances[1]/1000 if len(roots)>1 else None))
    with (HERE/"roots-by-case.csv").open("w") as file:
        w=csv.DictWriter(file,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    counts,number=np.unique([r["visible_candidates"] for r in rows],return_counts=True)
    next_dist=[r["next_chord_km"] for r in rows if r["next_chord_km"] is not None]
    summary=dict(cases=len(rows),visible_root_histogram={int(k):int(n) for k,n in zip(counts,number)},
                 worst_nearest_m=float(max(r["nearest_m"] for r in rows)),
                 next_chord_km_p10_p50_p90=np.percentile(next_dist,[10,50,90]).tolist())
    assert min(counts)>0 and summary["worst_nearest_m"]<.01
    (HERE/"verification.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    replay()
