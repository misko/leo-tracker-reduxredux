"""Compare *saved* maps with the known roof after inference."""
import argparse

import numpy as np
from map_receiver import Grid, OUT, read, write

def main(roof_lat, roof_lon):
    output=OUT/"grid-0.25"
    records=read(output/"areas.csv")
    grid=Grid(.25)
    area=grid.area.reshape(grid.shape)
    rows=[]
    for rec in sorted(set(row["recording"] for row in records)):
        with np.load(output/(rec+".npz")) as states:
            lat,lon=states["lat"],states["lon"]
            if not (lat[0] <= roof_lat < lat[-1] and lon[0] <= roof_lon < lon[-1]):
                raise ValueError("The surveyed site must lie between the saved latitude and longitude cell centers.")
            i=np.searchsorted(lat,roof_lat,side="right")-1
            j=np.searchsorted(lon,roof_lon,side="right")-1
            u,w=(roof_lat-lat[i])/grid.step,(roof_lon-lon[j])/grid.step
            kernel=np.outer([1-u,u],[1-w,w])
            for data in (r for r in records if r["recording"]==rec):
                rho=states[data["scenario"]]
                assert np.isclose((rho*area).sum(),1.)
                value=(rho[i:i+2,j:j+2]*kernel).sum()
                in90=value>=float(data["cut90"])*(1-1e-6)
                rows.append(dict(**data,roof_in_90=int(in90),roof_inside_any=int(value>0)))
    write(OUT/"postfit-roof-check.csv",rows)
    fine=OUT/"grid-0.125/areas.csv"
    if fine.is_file():
        link={(r["recording"],r["scenario"]):float(r["area90_km2"]) for r in read(fine)}
        ratios=[abs(float(r["area90_km2"])/link[r["recording"],r["scenario"]]-1) for r in rows]
        print(f"Largest relative 90% area change when grid spacing is halved: {max(ratios)*100:.3f}%")
    for key in dict.fromkeys(r["scenario"] for r in rows):
        select=[r for r in rows if r["scenario"]==key]
        sizes=[float(r["area90_km2"]) for r in select]
        print(f"{key:24} min {min(sizes):11,.0f}  median {np.median(sizes):11,.0f}  max {max(sizes):11,.0f}  covered {sum(r['roof_in_90'] for r in select)}")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latitude",type=float,required=True,help="Surveyed station latitude in degrees")
    parser.add_argument("--longitude",type=float,required=True,help="Surveyed station longitude in degrees")
    args=parser.parse_args()
    main(args.latitude,args.longitude)
