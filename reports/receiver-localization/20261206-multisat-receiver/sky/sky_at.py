"""Calculate geometric Starlink visibility at a WGS84 site and archived UTC."""
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import numpy as np

from make_sequences import EARLIER, HALF, catalog_block, original, select_at


def visible_satellites(lat, lon, midpoint_ns):
    ledger=EARLIER.parents[1]/"20261205-fullsamp07-tle-age/elements/catalogs.jsonl"
    entries=[json.loads(line) for line in ledger.read_text().splitlines()]
    causal=[row for row in entries if row["provider"]=="space-track" and row["archive"]=="qnap"
            and row["earliest_utc_ns"]<midpoint_ns-HALF]
    if not causal:
        raise ValueError("No Space-Track snapshot in this archive predates the requested science second.")
    source=max(causal,key=lambda row: row["earliest_utc_ns"])
    digest=source["catalog_sha256"]
    path=Path("/mnt/qnap01/mouse9911/tle/raw/space-track")/(digest+".tle")
    source_info={"source_file":str(path),"source_sha256":digest}
    cat,_,indices,epochs,numbers,_,p,v,code=catalog_block(source_info,midpoint_ns,0)
    site=1000*original.geodetic_to_ecef_km(lat,lon,0.)
    phi,lam=np.deg2rad((lat,lon))
    normal=np.array([np.cos(phi)*np.cos(lam),np.cos(phi)*np.sin(lam),np.sin(phi)])
    valid=np.all(code==0,axis=1)&(epochs<midpoint_ns-HALF)&(epochs>midpoint_ns-3*original.DAY)
    visible=select_at(1,p,valid,site,normal)
    rows=[]
    for index in visible:
        offset=p[index,1]-site
        slant_range=np.linalg.norm(offset)
        direction=offset/slant_range
        rows.append(dict(norad=numbers[index],name=cat.names[indices[index]],
                         elevation_deg=np.rad2deg(np.arcsin(direction@normal)),
                         range_km=slant_range/1000,range_rate_mps=direction@v[index,1],
                         element_epoch_ns=epochs[index],catalog_sha256=digest,
                         catalog_received_ns=source["earliest_utc_ns"]))
    return sorted(rows,key=lambda row: -row["elevation_deg"])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lat",type=float,required=True)
    parser.add_argument("--lon",type=float,required=True)
    parser.add_argument("--utc",required=True,help="Timezone-aware ISO 8601 midpoint, e.g. 2026-12-04T00:00:00Z")
    args=parser.parse_args()
    date=datetime.fromisoformat(args.utc.replace("Z","+00:00"))
    if date.utcoffset() is None or not (-90<=args.lat<=90 and -180<=args.lon<=180):
        parser.error("Supply an explicit timezone and valid geodetic coordinates in degrees.")
    delta=date.astimezone(timezone.utc)-datetime(1970,1,1,tzinfo=timezone.utc)
    ns=(delta.days*86400+delta.seconds)*10**9+delta.microseconds*1000
    stars=visible_satellites(args.lat,args.lon,ns)
    fields=("norad","name","elevation_deg","range_km","range_rate_mps",
            "element_epoch_ns","catalog_sha256","catalog_received_ns")
    writer=csv.DictWriter(sys.stdout,fieldnames=fields)
    writer.writeheader()
    writer.writerows(stars)
