"""Freeze a grouped random split using only names, acquisition cycles and associated identities."""
import csv
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path

OUT = Path(__file__).resolve().parent
R = OUT.parent


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def main():
    links = read(R/"20261206-fullsamp07-orbit-filters/hybrid/folds.csv")
    inside = read(R/"20261206-within-second-filters/kalman/roster.csv")
    mapping = {(r["recording"],int(r["clock"])):r for r in read(R/"20261205-fullsamp07-causal/frames/coverage.csv")}
    keys = defaultdict(set)
    for r in inside:
        keys[r["recording"],int(r["clock"])].add("inside")
    for r in links:
        keys[r["recording"],int(r["clock"])].add("between")
        keys[r["prior_rec"],int(r["prior_clock"])].add("source")
    parent={}
    def root(k):
        parent.setdefault(k,k)
        while k!=parent[k]:
            parent[k]=parent[parent[k]]
            k=parent[k]
        return k
    tokens=defaultdict(list)
    for key in keys:
        row=mapping[key]
        tokens["sat",row["norad"]].append(key)
        tokens["cycle",row["cycle"]].append(key)
    for members in tokens.values():
        for key in members[1:]:
            parent[root(key)]=root(members[0])
    for r in links:
        a=(r["recording"],int(r["clock"]))
        b=(r["prior_rec"],int(r["prior_clock"]))
        parent[root(a)]=root(b)
    groups=defaultdict(list)
    for k in keys:
        groups[root(k)].append(k)
    names={k:hashlib.sha256(str(sorted(v)).encode()).hexdigest()[:12] for k,v in groups.items()}
    rng=random.Random("rooftop-filter-sweep-20261206/v1")
    candidates=sorted(names.values())
    for _ in range(100000):
        confirm=set(rng.sample(candidates,round(len(candidates)/3)))
        counts=[sum(tag in tags and names[root(k)] in confirm for k,tags in keys.items()) for tag in ("inside","between")]
        if counts==[6,17]:
            break
    else:
        raise ValueError("failed to draw balanced partition")
    rows=[]
    for k,tags in sorted(keys.items()):
        g=names[root(k)]
        rows.append(dict(recording=k[0],clock=k[1],group=g,split="confirmation" if g in confirm else "development",
                         roles=",".join(sorted(tags)),norad=mapping[k]["norad"],cycle=mapping[k]["cycle"]))
    with (OUT/"partition.csv").open("w") as f:
        w=csv.DictWriter(f,fieldnames=rows[0]); w.writeheader(); w.writerows(rows)
    counts={tag:{split:sum(tag in r["roles"].split(",") and r["split"]==split for r in rows)
                 for split in ("development","confirmation")} for tag in ("inside","between","source")}
    print(counts,len(groups))
    info=dict(clocks_by_role=counts,groups=len(groups),confirmation_groups=len(confirm),
              sha256=hashlib.sha256((OUT/"partition.csv").read_bytes()).hexdigest())
    (OUT/"partition.json").write_text(json.dumps(info,indent=2)+"\n")


if __name__=="__main__":
    main()
