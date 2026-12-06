"""Check persisted emitter memberships, geometry and repeat design."""
import csv
import json
from pathlib import Path

import numpy as np

OUT=Path(__file__).resolve().parent


def check():
    max_rate_error=0.
    all_epochs=[]
    counts=[]
    elevations=[]
    rates=[]
    unique_satellites=set()
    for repeat in range(8):
        suffix=f"-{repeat}" if repeat else ""
        with (OUT/f"emissions{suffix}.csv").open() as f:
            rows=list(csv.DictReader(f))
        with np.load(OUT/f"sequences{suffix}.npz") as data, np.load(OUT/f"visibility{suffix}.npz") as roster:
            case_ids=data["case"]
            np.testing.assert_array_equal(case_ids,np.arange(256))
            epochs=data["time_ns"]
            all_epochs.append(epochs[:,0])
            np.testing.assert_array_equal(np.unique(epochs[:,0],return_counts=True)[1],np.full(16,16))
            assert set(np.diff(epochs,axis=1).ravel())==set(range(10**9,6*10**9,10**9))
            p,v,sites=data["true_p"],data["true_v"],data["true_site_ecef_m"]
            direction=p-sites[:,None]
            direction/=np.linalg.norm(direction,axis=2,keepdims=True)
            max_rate_error=max(max_rate_error,np.max(abs(np.sum(direction*v,axis=2)-data["true_range_rate_mps"])))
            assert max_rate_error<1e-7
            rates.extend(np.diff(epochs,axis=1).ravel()/1e9)
            counts.extend(data["visible_count"].ravel())
            elevations.extend(data["elevation_deg"].ravel())
            ids=data["norad"]
            unique_satellites.update(ids.ravel())
            assert all(len(set(numbers))==16 for numbers in ids)
            np.testing.assert_array_equal(ids.ravel(),[int(row["chosen_norad"]) for row in rows])
            np.testing.assert_array_equal(epochs.ravel(),[int(row["midpoint_ns"]) for row in rows])
            assert np.all(epochs.ravel()-500_000_000>np.array([int(row["catalog_received_ns"]) for row in rows]))
            assert np.all(epochs-500_000_000>data["element_epoch_ns"])
            assert np.all(epochs-3*86400*10**9<data["element_epoch_ns"])
            offsets,numbers=roster["offsets"],roster["norad"]
            np.testing.assert_array_equal(np.diff(offsets),data["visible_count"].ravel())
            for idx,(lo,hi) in enumerate(zip(offsets[:-1],offsets[1:])):
                valid=numbers[lo:hi]
                assert len(np.unique(valid))==hi-lo and ids.flat[idx] in valid
    assert all(len(set(times))==8 for times in np.array(all_epochs).T)
    return dict(sequences=8*256,observations=8*256*16,sites=256,distinct_start_epochs_per_site=8,
                catalogs_balanced_sites_per_epoch_per_repeat=16,
                unique_emitters=len(unique_satellites),all_chosen_satellites_in_roster=True,
                visible_counts_min_median_max=np.quantile(counts,[0,.5,1]).tolist(),
                elevation_deg_min_median_max=np.quantile(elevations,[0,.5,1]).tolist(),
                gap_counts_1_to_5=np.histogram(rates,np.arange(.5,6))[0].tolist(),
                maximum_range_rate_recalculation_error_mps=max_rate_error)


if __name__=="__main__":
    print(json.dumps(check(),indent=2))
