"""Before- and after-arrival comparisons on the historical intersection of linked folds."""
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent
STUDY = OUT.parents[1] / "20261206-fullsamp07-orbit-filters"
sys.path.insert(0, str(STUDY / "kalman"))
import run as kalman
sys.path.insert(0, str(kalman.ARCHIVE / "frames"))
import compare as orbit

read = kalman.bits.readcsv
write = kalman.bits.writecsv
AXES = tuple("xyz")
GAP = ("coast_constant", "coast_fullsamp07", "coast_gravity", "coast_ekf")
POST = ("post_fullsamp07", "post_ekf")
METHODS = GAP + POST
BANDS = {"all":slice(None), "mid":slice(16,43), "low":slice(0,16)}


def tle_midpoint(row):
    track = json.loads(Path(row["track"]).read_bytes())
    assert max(int(row["element_epoch_utc_ns"]),int(row["collected_utc_ns"])) < int(row["before_arm_utc_ns"])
    tle = track["tle"]
    catalog = orbit.parse_element_sets("\n".join(tle[k] for k in ("name","line1","line2"))+"\n")
    assert int(catalog.satellite_numbers[0]) == int(row["norad"])
    epoch = int(row["midpoint_utc_ns"])
    p,v = orbit.ecef(catalog,[epoch])
    times = track["science"]["utc_ns"]
    np.testing.assert_allclose(p[0], track["science"]["ecef_m"][times.index(epoch)],rtol=0,atol=.001)
    return np.stack([p[0],v[0]])


def coast_one(raw, filtered, dt):
    p,v,a = raw
    x, _ = kalman.propagate(raw[:2].ravel(), kalman.I,dt)
    xf, _ = kalman.propagate(filtered[:2].ravel(),kalman.I,dt)
    return {
        "coast_constant": np.array((p+dt*v, v, np.zeros(3))),
        "coast_fullsamp07": np.array((p+dt*v+.5*dt*dt*a, v+dt*a, a)),
        "coast_gravity": np.array((x[:3],x[3:],kalman.accel(x[:3],x[3:]))),
        "coast_ekf": np.array((xf[:3],xf[3:],kalman.accel(xf[:3],xf[3:]))),
    }


def main():
    rows = [r for r in read(kalman.ARCHIVE/"frames/coverage.csv") if int(r["paired"])]
    rows.sort(key=lambda r:(int(r["midpoint_utc_ns"]),r["recording"],int(r["clock"])))
    bykey = {}
    for r in rows:
        r["state"] = kalman.pack(r)
        bykey[r["recording"],int(r["clock"])] = r
    fullposterior, links = kalman.filter_scans(rows)
    link_index = {(r["recording"],r["clock"],r["fold"]):r for r in links}
    roster = {(r["recording"],r["clock"]):r for r in read(kalman.bits.ARCHIVE/"roster.csv")}
    target = defaultdict(dict)
    endpoint_rows = read(STUDY/"hybrid/folds.csv")
    for q in endpoint_rows:
        rec,c,f = q["recording"],int(q["clock"]),int(q["fold"])
        link = link_index[rec,c,f]
        assert (q["prior_rec"], int(q["prior_clock"])) == (link["prior_rec"], link["prior_clock"])
        target[rec,c][f] = (link,int(q["frames"]))
    assert len(target)==50 and len(endpoint_rows)==199
    details, scan_rows, state_rows, packed = [], [], [], []
    for (rec,c), links_for_clock in target.items():
        current = bykey[rec,c]
        truth_mid = tle_midpoint(current)
        frames = read(kalman.ARCHIVE/"frames/parts"/f"{rec}-c{c:02d}.csv")
        a,b = kalman.bits.readers(roster,rec,c,frames,[])
        mask = np.array([int(t["fold"]) in links_for_clock for t in frames])
        hold = [row for row,available in zip(frames,mask,strict=True) if available]
        left,right = a[mask],b[mask]
        qualified = ((left<0)==(right<0)) & (abs(left)>=.55) & (abs(right)>=.55)
        observed = left<0
        folds = np.asarray([int(r["fold"]) for r in hold])
        dt = np.array([float(r["time_s"])-.5 for r in hold])[:,None]
        truth = np.array([[[float(r[f"truth_{k}_m"]) for k in AXES],
                           [float(r[f"truth_v{k}_mps"]) for k in AXES]] for r in hold])
        matrices = {name:np.full((4,3,3),np.nan) for name in METHODS}
        for f,(link,nframes) in links_for_clock.items():
            assert int(np.count_nonzero(folds==f))==nframes
            prev = (link["prior_rec"], link["prior_clock"])
            past = bykey[prev]
            interval = (int(current["midpoint_utc_ns"])-int(past["midpoint_utc_ns"]))*1e-9
            assert abs(interval-link["interval_s"]) < 1e-8
            states = coast_one(past["state"][f], fullposterior[prev][f],interval)
            states["post_fullsamp07"] = current["state"][f]
            states["post_ekf"] = fullposterior[(rec,c)][f]
            for name,state in states.items():
                rf = np.linalg.norm(state[:2]-current["state"][f,:2],axis=1)
                tle = np.linalg.norm(state[:2]-truth_mid,axis=1)
                details.append(dict(recording=rec,clock=c,fold=f,prior_rec=prev[0],
                    prior_clock=prev[1],method=name,interval_s=interval,frames=nframes,
                    rf_mid_position_m=rf[0],rf_mid_velocity_mps=rf[1],tle_mid_position_m=tle[0],
                    tle_mid_velocity_mps=tle[1]))
                matrices[name][f] = state
                previous_state = fullposterior[prev][f] if name in ("coast_ekf","post_ekf") else past["state"][f]
                state_rows.append(dict(recording=rec,clock=c,fold=f,method=name,prior_state=previous_state.tolist(),
                    state=state.tolist(),previous=prev[0],prior_clock=prev[1],
                    epoch_utc_ns=int(current["midpoint_utc_ns"]),prior_epoch_utc_ns=int(past["midpoint_utc_ns"]),
                    tle_state=truth_mid.tolist()))
        for name in METHODS:
            p,v,acc = np.moveaxis(matrices[name][folds],1,0)
            xyz = p+dt*v+.5*dt*dt*acc
            vel = v+dt*acc
            if name=="post_fullsamp07":
                np.testing.assert_array_equal(xyz,kalman.bits.targets(hold,7))
            error = np.median(np.linalg.norm(np.stack((xyz,vel),axis=1)-truth,axis=2),axis=0)
            prediction = ((np.ascontiguousarray(xyz).view("<u8")[...,None]>>kalman.bits.SHIFTS)&1).astype(bool)
            hits = (prediction[:,None]==observed)&qualified
            fold_rows = [r for r in details if r["recording"]==rec and r["clock"]==c and r["method"]==name]
            row = dict(recording=rec,clock=c,norad=int(current["norad"]),method=name,frames=len(hold),
                       pos_m=error[0],vel_mps=error[1])
            for metric in ("rf_mid_position_m","rf_mid_velocity_mps","tle_mid_position_m","tle_mid_velocity_mps"):
                row[metric] = float(np.median([r[metric] for r in fold_rows]))
            for band,sl in BANDS.items():
                nh = hits[...,sl].sum((0,2,3))
                total = qualified[...,sl].sum((0,2,3))
                for j in range(4):
                    row[f"{band}_hits{j}"] = int(nh[j])
                    row[f"{band}_total{j}"] = int(total[j])
            scan_rows.append(row)
        packed.append(dict(recording=rec,clock=c,slots=[int(r["slot"]) for r in hold],folds=folds.tolist()))
    write(OUT/"per-fold.csv",details)
    write(OUT/"per-scan.csv",scan_rows)
    (OUT/"fold-states.json").write_text(json.dumps(state_rows,separators=(",",":"))+"\n")
    (OUT/"held-rows.json").write_text(json.dumps(packed,separators=(",",":"))+"\n")
    results = {}
    for name in METHODS:
        scored = [r for r in scan_rows if r["method"]==name]
        assert len(scored)==len({r["recording"] for r in scored})==50
        result = {m:np.median([r[m] for r in scored]) for m in (
            "rf_mid_position_m","rf_mid_velocity_mps","tle_mid_position_m","tle_mid_velocity_mps","pos_m","vel_mps")}
        for band in BANDS:
            counted = [[sum(r[f"{band}_{s}{j}"] for r in scored) for j in range(4)]
                       for s in ("hits","total")]
            result[band+"_counts"] = counted
            result[band+"_agreement_pct"] = (100*np.asarray(counted[0])/counted[1]).tolist()
        results[name] = result
    assert results["post_fullsamp07"]["all_counts"][0][0] == 1462119
    assert results["post_fullsamp07"]["all_counts"][1][0] == 2073655
    total_frames = sum(len(p["slots"]) for p in packed)
    assert total_frames == 23047
    q = [r for r in details if r["method"]=="post_fullsamp07"]
    out = dict(scans=len(target),fold_links=len(q),held_frames=total_frames,
               distinct_spacecraft_candidates=len({r["norad"] for r in scan_rows}),
               interval_min_med_max_s=np.percentile([r["interval_s"] for r in q],[0,50,100]).tolist(),
               results=results)
    (OUT/"summary.json").write_text(json.dumps(out,indent=2)+"\n")
    for k,v in results.items():
        print(k,*[round(v[key],5) for key in ("rf_mid_position_m","rf_mid_velocity_mps","pos_m","vel_mps")],round(v["all_agreement_pct"][0],5))


if __name__=="__main__":
    main()
