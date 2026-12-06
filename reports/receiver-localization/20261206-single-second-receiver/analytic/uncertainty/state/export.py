"""Reconstruct historical candidate ensembles and attach disjoint empirical orbit discrepancies."""
import csv
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from scipy.special import softmax

OUT = Path(__file__).resolve().parent
STUDY = OUT.parents[2]
RESEARCH = STUDY.parent
sys.path.insert(0, str(STUDY))
from map_receiver import accel

FIELDS = [f"{i}_m" for i in "xyz"]+[f"v{i}_mps" for i in "xyz"]+[f"a{i}_mps2" for i in "xyz"]
RTN = ("dr_m","dt_m","dn_m","dvr_mps","dvt_mps","dvn_mps")


def read(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def write(path, rows):
    with path.open("w") as stream:
        writer=csv.DictWriter(stream,fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def basis(p,v):
    radial=p/np.linalg.norm(p)
    normal=np.cross(p,v+np.cross([0.,0.,7.292115e-5],p))
    normal/=np.linalg.norm(normal)
    frame=np.column_stack((radial,np.cross(normal,radial),normal))
    np.testing.assert_allclose(frame.T@frame,np.eye(3),atol=5e-15)
    return frame


def native_hypotheses(roster):
    rows=[]
    for r in roster:
        archive=Path(r["clock_input"])
        with np.load(archive) as z:
            for key in ("native","rf"):
                np.testing.assert_equal(z[key+"_sha"].item(),r[key+"_sha"])
                assert hashlib.sha256(Path(r[key+"_path"]).read_bytes()).hexdigest()==r[key+"_sha"]
            np.testing.assert_equal(z["recording"].item(),r["recording"])
            np.testing.assert_equal(z["clock"].item(),int(r["clock"]))
            arms=list(z["arms"]); fam=list(z["raw_names"])
            indices=[arms.index({"XY":"old_XY","XZ":"old_XZ","YZ":"old_YZ","prefix":"FULLSAMP07"}.get(f,f)) for f in fam]
            for fold in range(4):
                candidates=z["states"][indices,fold]
                winner=z["selected"][fold]
                assert winner>=0 and z["eligible"][fold,winner]
                np.testing.assert_array_equal(candidates[winner],z["states"][arms.index("protected"),fold])
                # Keep the actual winner's name for exact duplicate coordinate tuples.
                scores=z["raw_scores"][fold]
                order=sorted(np.flatnonzero(z["eligible"][fold]),key=lambda i:(-scores[i],i!=winner,i))
                distinct=[]
                for i in order:
                    if not any(np.array_equal(candidates[i],candidates[j]) for j in distinct):
                        distinct.append(i)
                for i,w in zip(distinct,softmax(16*scores[distinct])/4,strict=True):
                    rows.append(dict(recording=r["recording"],clock=r["clock"],fold=fold,family=fam[i],
                                     winner=int(np.array_equal(candidates[i],candidates[winner])),
                                     weight=float(w),score=float(scores[i]),**dict(zip(FIELDS,candidates[i].ravel(),strict=True))))
    return rows


def states(rows):
    return np.array([[float(r[k]) for k in FIELDS] for r in rows])


def branch_weights(rows):
    w=np.array([float(r["weight"]) for r in rows])
    np.testing.assert_allclose(w.sum(),1.,rtol=0,atol=2e-14)
    for f in range(4):
        group=np.array([int(r["fold"])==f for r in rows])
        np.testing.assert_allclose(w[group].sum(),.25,rtol=0,atol=2e-14)
        assert sum(int(r["winner"]) for r in np.array(rows,dtype=object)[group])==1
    return w


def main():
    donor_table=read(STUDY/"global256/development-state-errors-rtn.csv")
    residuals=np.array([[float(r[k]) for k in RTN] for r in donor_table])
    blind=read(STUDY/"blind-state/candidates.csv")
    names=set(r["recording"] for r in blind)
    roster=[r for r in read(RESEARCH/"20261206-within-second-filters/kalman/roster.csv") if r["recording"] in names]
    assert len(names)==len(roster)==6 and len(donor_table)==10
    split=read(RESEARCH/"20261206-filter-sweep/partition.csv")
    groups=lambda role:{r["group"] for r in split if r["split"]==role and "inside" in r["roles"].split(",")}
    assert groups("development").isdisjoint(groups("confirmation"))
    native=native_hypotheses(roster)
    write(OUT/"native-candidates.csv",native)
    write(OUT/"transfer-residuals.csv",donor_table)

    expanded=[];covrows=[];details=[]
    for name in sorted(names):
        for model,data in (("native",native),("blind",blind)):
            rows=[r for r in data if r["recording"]==name]
            w=branch_weights(rows)
            state=states(rows)
            winners=states([r for r in rows if int(r["winner"])==1])
            center=np.median(winners,axis=0)
            clouds=[(model+"-candidates",state,w),(model+"-winners",winners,np.full(len(winners),.25))]
            if model=="blind":
                corrected=[]
                for row,estimate in zip(rows,state,strict=True):
                    p,v,a=estimate.reshape(3,3)
                    np.testing.assert_allclose(a,accel(p,v),atol=1e-12,rtol=0)
                    axes=basis(p,v)
                    for donor,e in zip(donor_table,residuals,strict=True):
                        pt,vt=estimate[:6].reshape(2,3)-e.reshape(2,3)@axes.T
                        adjusted=np.r_[pt,vt,accel(pt,vt)]
                        weight=float(row["weight"])/len(donor_table)
                        corrected.append((adjusted,weight))
                        expanded.append(dict(recording=name,clock=row["clock"],fold=row["fold"],family=row["family"],
                                             donor=donor["recording"],weight=weight,origin_winner=int(row["winner"]),
                                             **dict(zip(FIELDS,adjusted,strict=True))))
                clouds.append(("blind-plus-transfer",np.array([q[0] for q in corrected]),np.array([q[1] for q in corrected])))
            for label,pop,weights in clouds:
                mu=weights@pop
                cov=(pop-mu).T@(weights[:,None]*(pop-mu))
                np.testing.assert_allclose(cov,cov.T,rtol=1e-11,atol=1e-7)
                fields=dict(recording=name,clock=rows[0]["clock"],model=label)
                covrows.extend(fields|dict(component=field,mean=mu[k],**dict(zip(FIELDS,cov[k],strict=True))) for k,field in enumerate(FIELDS))
                dist=np.linalg.norm(pop[:,:3]-center[:3],axis=1)
                speed=np.linalg.norm(pop[:,3:6]-center[3:6],axis=1)
                def q90(val):
                    sort=np.argsort(val)
                    return val[sort[np.searchsorted(np.cumsum(weights[sort]),.9)]]
                details.append(fields|dict(states=len(pop),p90_m=q90(dist),v90_mps=q90(speed),weight_over_100km=weights[dist>100000].sum()))
    write(OUT/"blind-candidate-plus-transfer.csv",expanded)
    write(OUT/"moment-matrices.csv",covrows)
    write(OUT/"spread-by-recording.csv",details)
    scale=residuals.std(axis=0)
    c=np.corrcoef(residuals,rowvar=False)
    summary=dict(confirmation=len(names),native_candidates=len(native),blind_candidates=len(blind),expanded=len(expanded),
                 donor_order=RTN,donor_mean=residuals.mean(axis=0).tolist(),donor_sd=scale.tolist(),
                 donor_population_covariance=np.cov(residuals.T,bias=True).tolist(),donor_correlation=c.tolist())
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2)+"\n")


if __name__=="__main__": main()
