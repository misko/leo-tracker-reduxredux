"""Build reproducible paired timing residuals for nested, distinct-satellite sequences."""
import csv
import itertools
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment, minimize
from scipy.special import gammaln
from scipy.stats import f

OUT = Path(__file__).resolve().parent
OLD = OUT.parents[1]/"20261206-single-second-receiver"/"global256"
RATE_BIAS_SD = 299.792458
DRIFT_SD = 5.
SEED = 26061572
N_SITES = 256
N_VISITS = 16


def read(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def write(path, rows):
    with path.open("w") as stream:
        writer = csv.DictWriter(stream,fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def error(rows):
    return np.array([[float(r["rate_error_mps"]),float(r["accel_error_mps2"])] for r in rows])


def fit_t(data):
    """Fit an elliptical bivariate t on calibration spacecraft, retaining paired scatter."""
    center=np.median(data,axis=0)
    unit=np.quantile(abs(data-center),.5,axis=0)/.6744897501960817
    x=(data-center)/unit
    def parameters(t):
        L=np.array([[np.exp(t[2]),0],[t[3],np.exp(t[4])]])
        return t[:2],L,t[5]
    def nll(t):
        loc,L,df=parameters(t)
        d=np.linalg.solve(L,(x-loc).T)
        norm=np.log(np.diag(L)).sum()+np.log(np.pi*df)+gammaln(df/2)-gammaln((df+2)/2)
        return len(x)*norm+((df+2)/2)*np.log1p((d*d).sum(0)/df).sum()
    bounds=[(None,None),(None,None),(-4,4),(-8,8),(-4,4),(1.1,40)]
    fits=[minimize(nll,[0,0,0,0,0,df],method="L-BFGS-B",bounds=bounds,
                   options={"ftol":1e-12,"gtol":1e-6,"maxiter":400}) for df in (2.1,4.,10.)]
    fit=min(fits,key=lambda z:z.fun)
    assert fit.success,fit.message
    loc,L,df=parameters(fit.x)
    physical_L=unit[:,None]*L
    return center+loc*unit,physical_L@physical_L.T,df


def score_t(data,loc,scatter,df):
    L=np.linalg.cholesky(scatter)
    d=np.linalg.solve(L,(data-loc).T)
    q=(d*d).sum(0)
    return {str(n):int((q<=2*f.ppf(n,2,df)).sum()) for n in (.5,.9,.95)}


def allocate(rng, first, ndonor):
    """A slot draws each donor three or four times, without repeats within each site."""
    selection=np.empty((N_SITES,N_VISITS),int)
    for k in range(N_VISITS):
        arr=np.tile(np.arange(ndonor),N_SITES//ndonor)
        pool=np.r_[arr,rng.permutation(ndonor)[:N_SITES-len(arr)]]
        if k==0:
            selection[:,k]=first if first is not None else rng.permutation(pool)
        else:
            costs=rng.random((N_SITES,N_SITES))
            banned=(selection[:,:k,None]==pool[None,None,:]).any(1)
            row,col=linear_sum_assignment(costs+1e5*banned)
            assert not banned[row,col].any()
            selection[row,k]=pool[col]
    for seq in selection:
        assert len(np.unique(seq))==N_VISITS
    for col in selection.T:
        counts=np.bincount(col,minlength=ndonor)
        assert np.all((counts>=3)&(counts<=4))
    return selection


def describe_pairs(rows):
    pools=defaultdict(list)
    pairs=[]
    for i,j in itertools.combinations(rows,2):
        if int(i["midpoint_utc_ns"])>int(j["midpoint_utc_ns"]): i,j=j,i
        dt=(int(j["midpoint_utc_ns"])-int(i["midpoint_utc_ns"]))*1e-9
        if dt>60: continue
        same=i["norad"]==j["norad"]
        key="same_spacecraft" if same else ("simultaneous_distinct_spacecraft" if dt==0 else "nearby_distinct_spacecraft")
        diff=error([j])[0]-error([i])[0]
        pools[key].append([dt,*diff])
        pairs.append(dict(kind=key,first=i["recording"],first_clock=i["clock"],first_norad=i["norad"],
                          second=j["recording"],second_clock=j["clock"],second_norad=j["norad"],
                          gap_s=dt,rate_err_difference_mps=diff[0],accel_err_difference_mps2=diff[1]))
    stats={}
    for key,block in pools.items():
        col=np.array(block)
        info=dict(n=len(col),gap_s=np.quantile(col[:,0],[0,.5,1]).tolist(),
                  median_abs_rate_delta_mps=np.median(abs(col[:,1])),
                  median_abs_accel_delta_mps2=np.median(abs(col[:,2])))
        if min(col[:,0])>0:
            info["median_abs_rate_delta_over_gap_mps2"]=np.median(abs(col[:,1]/col[:,0]))
            info["p90_abs_rate_delta_over_gap_mps2"]=np.quantile(abs(col[:,1]/col[:,0]),.9)
        stats[key]=info
    write(OUT/"nearby-pairs.csv",pairs)
    return stats


def main():
    all_rows=read(OLD/"noise-per-spacecraft.csv")
    cal=[r for r in all_rows if r["split"]=="calibration"]
    test=[r for r in all_rows if r["split"]=="test"]
    train_ids=np.array([int(r["norad"]) for r in cal])
    test_ids=np.array([int(r["norad"]) for r in test])
    assert len(cal)==len(test)==66 and set(train_ids).isdisjoint(test_ids)
    training,challenge=error(cal),error(test)
    loc,scale,df=fit_t(training)
    covariance=np.cov(training.T)
    representative={int(r["case"]):int(r["error_donor"]) for r in read(OLD/"maps-0.25.csv") if r["method"]=="both"}
    lookup={n:i for i,n in enumerate(test_ids)}
    first=np.array([lookup[representative[i]] for i in range(N_SITES)])
    qty={"calibration_size":len(cal),"test_size":len(test),"df":df,"location":loc.tolist(),
         "t_scale":scale.tolist(),"sample_covariance":covariance.tolist(),
         "t_covariance":(scale*df/(df-2)).tolist() if df>2 else None,
         "train_elliptical_coverage":score_t(training,loc,scale,df),
         "test_elliptical_coverage":score_t(challenge,loc,scale,df),
         "bias_sd_mps":RATE_BIAS_SD,"drift_sd_mps2":DRIFT_SD,"max_sequence_observations":N_VISITS,
         "nearby_pairs":describe_pairs(read(OLD/"noise.csv"))}
    for repeat,seq in enumerate(np.random.SeedSequence(SEED).spawn(8)):
        gen,bgen,dgen=(np.random.default_rng(s) for s in seq.spawn(3))
        draw=allocate(gen,first if repeat==0 else None,len(test))
        noise=challenge[draw]-loc
        name="noise.npz" if repeat==0 else f"noise-{repeat}.npz"
        np.savez_compressed(OUT/name,eps=noise,donor_norad=test_ids[draw],shared_bias_mps=bgen.normal(0,RATE_BIAS_SD,N_SITES),
            shared_drift_mps2=dgen.normal(0,DRIFT_SD,N_SITES),t_df=df,t_scale=scale,t_location=loc,
            sample_covariance=covariance,bias_sd_mps=RATE_BIAS_SD,drift_sd_mps2=DRIFT_SD,
            calibration_norad=train_ids,calibration_centered_errors=training-loc,repeat=repeat)
        with np.load(OUT/name) as checked:
            np.testing.assert_array_equal(checked["donor_norad"],test_ids[draw])
            np.testing.assert_allclose(checked["eps"]+loc,challenge[draw],atol=1e-10)
    (OUT/"summary.json").write_text(json.dumps(qty,indent=2)+"\n")
    print(json.dumps(qty,indent=2))


if __name__=="__main__": main()
