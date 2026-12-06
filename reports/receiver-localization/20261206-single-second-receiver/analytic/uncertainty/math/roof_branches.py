"""Decompose local conditional receiver uncertainty at rooftop RF medoid intersections."""
import json
import sys
from pathlib import Path
import numpy as np

OUT=Path(__file__).resolve().parent
sys.path.insert(0,str(OUT.parent))
from replay_regions import states_and_weights, read, write, RATE_BIAS_SD, ROOT
from verify import candidates, f, jacobians, surface_step, AXES


def ellipse(cov):
    vals,vec=np.linalg.eigh(cov)
    radii=np.sqrt(4.605170185988092*np.maximum(0,vals))/1000
    east,north=vec[:,1]
    return dict(minor90_km=radii[0],major90_km=radii[1],major_bearing_from_north_deg=np.degrees(np.arctan2(east,north))%180,
                sigma_east_km=np.sqrt(cov[0,0])/1000,sigma_north_km=np.sqrt(cov[1,1])/1000)


def main():
    table=read(ROOT/"blind-state/candidates.csv")
    transferred=read(OUT.parent/"state/blind-candidate-plus-transfer.csv")
    rates=read(ROOT/"rates/rates.csv")
    branches=[]; cases=[]
    for row in rates:
        rec=row["recording"]
        subset=[r for r in table if r["recording"]==rec and r["clock"]==row["clock"]]
        states,_,center=states_and_weights(subset)
        _,p,v,a=states[center]
        roots=candidates(p,v,a,float(row["rate_mps"]),float(row["accel_mps2"]))
        medoid=subset[center]
        cases.append(dict(recording=rec,clock=row["clock"],fold=medoid["fold"],family=medoid["family"],roots=len(roots)))
        donor=[d for d in transferred if all(d[k]==medoid[k] for k in ("recording","clock","fold","family"))]
        assert len(donor)==10
        near=np.array([[float(d[k]) for k in ("x_m","y_m","z_m","vx_mps","vy_mps","vz_mps","ax_mps2","ay_mps2","az_mps2")] for d in donor])
        sample=np.diag([float(row["se_rate_mps"])**2,float(row["se_accel_mps2"])**2])
        sample[0,1]=sample[1,0]=float(row["cov_rate_accel"])
        nuisance=np.diag([RATE_BIAS_SD**2,15.**2])
        for j,r in enumerate(roots):
            H,G,B=jacobians(r,p,v,a)
            output=np.array([f(r,*s.reshape(3,3)) for s in near])
            discrepancy=output-f(r,p,v,a)
            mean=discrepancy.mean(axis=0)
            transfer=(discrepancy-mean).T@(discrepancy-mean)/len(donor)
            inv=np.linalg.inv(G)
            correction=-(inv@mean)/1000
            up=r/AXES**2
            location=dict(lat_deg=np.degrees(np.arctan2(up[2],np.hypot(*up[:2]))),lon_deg=np.degrees(np.arctan2(up[1],up[0])))
            for label,R in [("sampling",sample),("nuisance",nuisance),("ten_donor_spread",transfer),
                            ("all_independent",sample+nuisance+transfer)]:
                factor=np.linalg.cholesky(R)
                C=inv@R@inv.T
                # Test the tangent approximation around the unshifted nominal branch.
                phi=np.arange(32)*2*np.pi/32
                desired=np.sqrt(4.605170185988092)*factor@np.array([np.cos(phi),np.sin(phi)])
                edge=surface_step(r,B,(inv@desired).T)
                actual=f(edge,p,v,a)-f(r,p,v,a)
                whitened=np.linalg.solve(factor,actual.T-desired)
                max_mismatch=np.linalg.norm(whitened,axis=0).max()/np.sqrt(4.605170185988092)
                has_horizon=bool(np.any(np.sum((p-edge)*edge/AXES**2,axis=1)<0))
                shifted = label in ("ten_donor_spread","all_independent")
                branches.append(cases[-1]|dict(branch=j,source=label,**location,**ellipse(C),
                    cov_en_m2=C[0,1],sigma_rate_mps=np.sqrt(R[0,0]),sigma_slope_mps2=np.sqrt(R[1,1]),
                    mean_change_pred_rate_mps=mean[0] if shifted else 0.,
                    mean_change_pred_slope_mps2=mean[1] if shifted else 0.,
                    east_center_shift_km=correction[0] if shifted else 0.,
                    north_center_shift_km=correction[1] if shifted else 0.,
                    max_fractional_nonlinear_remainder=max_mismatch,ellipse_crosses_horizon=int(has_horizon)))
    write(OUT/"local-branches.csv",branches)
    (OUT/"local-branches.json").write_text(json.dumps(cases,indent=2)+"\n")
    print(cases)
    print([(r["branch"],r["source"],round(r["minor90_km"],3),round(r["major90_km"],3),round(r["east_center_shift_km"],3),round(r["north_center_shift_km"],3),round(r["max_fractional_nonlinear_remainder"],3),r["ellipse_crosses_horizon"]) for r in branches if r["recording"]==cases[0]["recording"]])


if __name__=="__main__": main()
