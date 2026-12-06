"""Explore larger inflation on development data only after the main configurations were locked."""
import json
from collections import defaultdict
from summary import read,summarise,ROOT,MATCHED
from sweep import within,between,Settings,BASE,write

levels=[64,256,4096]
configs=[Settings(*BASE,inflation=x) for x in levels]
split=read(ROOT.parent/"partition.csv")
dev={role:{r["recording"] for r in split if role in r["roles"].split(",") and r["split"]=="development"} for role in ("inside","between")}
assert len(dev["inside"])==10 and len(dev["between"])==33
rows=within(configs,dev["inside"])+between(configs,dev["between"])
rows=[r for r in rows if r["phase"]!="gap"]
write(ROOT/"boundary-development-scans.csv",rows)
measurements=defaultdict(list)
for r in read(MATCHED/"inside/per-scan.csv"):
    if r["recording"] not in dev["inside"] or r["method"] not in ("prior_quarter","same_quarter"):
        continue
    phase="inside_forward" if r["method"]=="prior_quarter" else "inside_complete"
    measurements[phase].append(dict(frames=r["frames"],pos_m=r["position_m"],vel_mps=r["velocity_mps"],rf_pos_m="",rf_vel_mps="",
                    **{f"hit{i}":r[f"hit{i}_0"] for i in range(4)}, **{f"den{i}":r[f"qualified{i}_0"] for i in range(4)}))
for r in read(MATCHED/"between-reference/per-scan.csv"):
    if r["recording"] in dev["between"] and r["method"]=="post_fullsamp07":
        measurements["after_return"].append(dict(frames=r["frames"],pos_m=r["pos_m"],vel_mps=r["vel_mps"],rf_pos_m="",rf_vel_mps="",
                    **{f"hit{i}":r[f"all_hits{i}"] for i in range(4)},**{f"den{i}":r[f"all_total{i}"] for i in range(4)}))
report={}
main=json.loads((ROOT/"summary.json").read_text())
for phase in ("inside_forward","inside_complete","after_return"):
    scores={"1":main[phase]["default_scores"]["development"],"16":main[phase]["selected_scores"]["development"]}
    for x,c in zip(levels,configs,strict=True):
        scores[str(x)]=summarise([r for r in rows if r["config"]==c.name and r["phase"]==phase])
    scores["independent_measurement"]=summarise(measurements[phase])
    assert len({s["frames"] for s in scores.values()})==1
    report[phase]=scores
(ROOT/"boundary-development.json").write_text(json.dumps(report,indent=2)+"\n")
for k,v in report.items():print(k,[(c,round(s["agreement_pct"],4),round(s["vel_mps"],4)) for c,s in v.items()])
