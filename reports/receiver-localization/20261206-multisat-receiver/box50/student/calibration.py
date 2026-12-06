"""Validate the 90% level after calibration on disjoint receiver sites."""
import csv
from concurrent.futures import ThreadPoolExecutor
import json
from types import SimpleNamespace

import numpy as np
from study import BOX,HERE,NOBS,load,run_case
from calibrate import selected_sites,SEED

def main():
    base=json.loads((HERE/'estimates.json').read_text())
    opts=SimpleNamespace(**base['options'])
    opts.save_example=False
    train=selected_sites()
    reference={}
    with (HERE/'estimates.csv').open() as f:
        for r in csv.DictReader(f):
            reference[int(r['case']),int(r['repeat']),int(r['n'])]=r
    cutoffs={}
    for n in NOBS:
        rank=np.sort([float(v['truth_rank']) for (i,_,N),v in reference.items() if N==n and i in train])
        cutoffs[n]=float(np.nextafter(rank[int(np.ceil(.9*len(rank)))-1],1.))
    opts.cutoffs=cutoffs
    archives={j:load(j) for j in range(8)}
    with np.load(BOX/'boxes.npz') as ar: box=dict(ar)
    jobs=[(j,i) for i in range(256) if i not in train for j in range(8)]
    with ThreadPoolExecutor(5) as ex:
        held=[r for rr in ex.map(lambda target:run_case(target,archives,box,opts),jobs) for r in rr]
    with (HERE/'calibration-held.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=held[0]);writer.writeheader();writer.writerows(held)
    rng=np.random.default_rng(SEED)
    draws=rng.integers(128,size=(5000,128))
    out={}
    for n in NOBS:
        rr=[r for r in held if r['n']==n]
        assert len(rr)==1024
        for r in rr:
            orig=reference[r['case'],r['repeat'],n]
            assert int(orig['covered90'])==r['covered90']
            np.testing.assert_allclose(float(orig['area90_km2']),r['area90_km2'],rtol=1.e-9)
        arr=lambda key:np.array([r[key] for r in rr])
        cov=arr('calibrated_covered')
        out[n]=dict(cutoff=cutoffs[n],held_sites=128,held_sequences=1024,nominal_coverage=arr('covered90').mean(),
            calibrated_coverage=cov.mean(),held_site_bootstrap_95=np.percentile(cov.reshape(128,8).mean(axis=1)[draws].mean(axis=1),[2.5,97.5]).tolist(),
            nominal_area50_km2=np.median(arr('area90_km2')),calibrated_area50_km2=np.median(arr('calibrated_area_km2')))
    (HERE/'calibration.json').write_text(json.dumps(out,indent=2)+'\n')
    print(json.dumps(out))
if __name__=='__main__':main()
