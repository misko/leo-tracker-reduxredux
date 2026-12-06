"""Compare WGS84 root displacement and its first derivative using the fixed 256 simulations."""
import json
from pathlib import Path
import sys
import numpy as np

OUT=Path(__file__).resolve().parent
STUDY=OUT.parents[2]
sys.path[:0]=[str(STUDY),str(STUDY/"analytic")]
from map_receiver import accel, geometry, write
from solve import AXES, candidates


def jac(r,p,v,a):
    q=p-r
    d=np.linalg.norm(q)
    u=q/d
    up=r/AXES**2;up/=np.linalg.norm(up)
    e=np.cross([0.,0.,1.],up);e/=np.linalg.norm(e)
    basis=np.column_stack((e,np.cross(up,e)))
    g=u@v;ta=a-u*(a@u);tv=v-u*g
    gr=-tv/d
    hr=-ta/d + (2*g*tv+(tv@tv)*u)/d**2
    Jr=np.stack((gr,hr))@basis
    _,_,gp,gv,hp,hv=geometry(r[None,:],p,v,a)
    Js=np.stack((np.r_[gp[0],gv[0]],np.r_[hp[0],hv[0]]))
    return Jr, Js,basis


def main():
    with np.load(STUDY/"global256/orbits.npz") as f:
        all_data=dict(f)
    rows=[]
    for i in range(256):
        get=lambda k:all_data[k][i]
        r,p,v,a=map(get,("true_site_ecef_m","true_p","true_v","true_a"))
        pt,vt=map(get,("measured_p","measured_v"))
        at=a+(accel(pt,vt)-accel(p,v))
        rate,slope=map(get,("true_range_rate_mps","true_range_accel_mps2"))
        Jr,Js,basis=jac(r,p,v,a)
        angle=np.linalg.det(Jr)/(np.linalg.norm(Jr[0])*np.linalg.norm(Jr[1]))
        pred=-basis@np.linalg.solve(Jr,Js@np.r_[pt-p,vt-v])
        roots=candidates(pt,vt,at,rate,slope)
        originals=candidates(p,v,a,rate,slope)
        np.testing.assert_array_less(min(np.linalg.norm(q-r) for q in originals),1e-4)
        # Distinguish disappearance of the truth-side branch from survival of its distant mirror.
        # Surface normals are fixed outward and all east/north bases are right handed.
        signs=[np.sign(np.linalg.det(jac(q,pt,vt,at)[0])) for q in roots]
        matching=[q for q,s in zip(roots,signs,strict=True) if s==np.sign(angle)]
        same_sign=min(matching,key=lambda q:np.linalg.norm(q-r)) if matching else None
        nearest=min(roots,key=lambda q:np.linalg.norm(q-r)) if roots else None
        rows.append(dict(case=i,unperturbed_count=len(originals),perturbed_count=len(roots),same_orientation_count=len(matching),
            tangent_sin=abs(angle),predicted_displacement_m=np.linalg.norm(pred),
            nearest_visible_displacement_m="" if nearest is None else np.linalg.norm(nearest-r),
            truth_branch_displacement_m="" if same_sign is None else np.linalg.norm(same_sign-r),
            linearization_error_m="" if same_sign is None else np.linalg.norm(same_sign-r-pred)))
        if len(originals)>1:
            assert len({np.sign(np.linalg.det(jac(q,p,v,a)[0])) for q in originals})==2
    write(OUT/"global-check-by-case.csv",rows)
    missing=[d for d in rows if not d["same_orientation_count"]]
    qs=lambda rs,col:np.percentile([r[col] for r in rs],[50,90,100]).tolist() if rs else None
    matched=[d for d in rows if d["same_orientation_count"]]
    def describe(rs):
        return dict(cases=len(rs),truth_branch_displacement_m_p50_p90_max=qs(rs,"truth_branch_displacement_m"),
            linearization_error_m_p50_p90_max=qs(rs,"linearization_error_m"))
    summary=dict(all_cases=len(rows),rootless=sum(not r["perturbed_count"] for r in rows),missing_truth_branch=len(missing),
        distant_mirror_only=sum(r["perturbed_count"]>0 for r in missing),near_tangent_sin_lt_0_1=int(sum(r["tangent_sin"]<.1 for r in rows)),
        matched=describe(matched),matched_near_tangent=describe([r for r in matched if r["tangent_sin"]<.1]),
        matched_other=describe([r for r in matched if r["tangent_sin"]>=.1]),
        missing_near_tangent=int(sum(r["tangent_sin"]<.1 for r in missing)),
        any_visible_nearest_m_p50_p90_max=qs([r for r in rows if r["perturbed_count"]],"nearest_visible_displacement_m"))
    (OUT/"global-check.json").write_text(json.dumps(summary,indent=2)+"\n")
    print(json.dumps(summary,indent=2))


if __name__=="__main__": main()
