"""Measure bounded RF joint-mode errors using the same global-study conditional states and clocks."""
import argparse
import csv
import ctypes
import json
from pathlib import Path
import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np

HERE=Path(__file__).resolve().parent
BOX=HERE.parent
ROOT=BOX.parent
sys.path.insert(0,str(ROOT/'alias'))
from run_robust import data
sys.path.insert(0,str(BOX))
from boxgeo import distance_km, forward

PTR=np.ctypeslib.ndpointer(np.float64,flags='C_CONTIGUOUS')
LIB=ctypes.CDLL(str(HERE/'bounded.so'))
LIB.bounded_mode.argtypes=[ctypes.c_double]*2+[ctypes.c_int]*5+[PTR,ctypes.c_double]+[PTR]*4
LIB.bounded_mode.restype=None
LIB.direct_box.argtypes=[ctypes.c_double]*4+[PTR]
LIB.direct_box.restype=None
NS=(1,2,4,8,16)

def read(path):
    with path.open() as handle: return list(csv.DictReader(handle))
def write(path,rows):
    with path.open('w') as handle:
        writer=csv.DictWriter(handle,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

def evaluate(task,box,fine):
    rep,i=task
    time,obs,scatter,df,_,_,top,cov=data(rep,True)
    center_lat=float(box['center_lat'][rep,i]);center_lon=float(box['center_lon'][rep,i])
    true_e=box['truth_east_km'][rep,i];true_n=box['truth_north_km'][rep,i]
    center_error=float(np.hypot(true_e,true_n))
    states=np.ascontiguousarray(top[i,:,0,:]);result=np.empty(5)
    rows=[]
    for n in NS:
        for name,flag,scale in [('gaussian-mode',0,cov),('student-mode',1,scatter)]:
            div,seeds,it=(16,4,60) if fine else (8,2,25)
            LIB.bounded_mode(center_lat,center_lon,n,flag,div,seeds,it,scale,float(df),states,
                             time[i],obs[i],result)
            east,north,lat,lon,score=result
            e=abs(east)>24.99999;no=abs(north)>24.99999
            rows.append(dict(repeat=rep,case=i,n=n,method=name,east_km=east,north_km=north,
                latitude=lat,longitude=lon,score=score,center_error_km=center_error,
                boundary=int(e or no),corner=int(e and no)))
    true_lat,true_lon=forward(center_lat,center_lon,true_e,true_n)
    errors=distance_km(true_lat,true_lon,[r['latitude'] for r in rows],[r['longitude'] for r in rows])
    for row,error in zip(rows,errors,strict=True):row['error_km']=float(error)
    return rows

def main(args):
    with np.load(BOX/'boxes.npz') as archive: box=dict(archive)
    with np.load(ROOT/'sky/sequences.npz') as archive:
        lat=archive['true_site_lat_deg'];lon=archive['true_site_lon_deg']
    max_error=0
    for rep in range(8):
        for case in range(256):
            dest=np.empty(2)
            LIB.direct_box(*(box[k][rep,case] for k in ('center_lat','center_lon','truth_east_km','truth_north_km')),dest)
            dlat=np.deg2rad(dest[0]-lat[case]);dlon=np.deg2rad((dest[1]-lon[case]+180)%360-180)
            error=6371009*np.hypot(dlat,np.cos(np.deg2rad(lat[case]))*dlon)
            max_error=max(error,max_error)
    assert max_error<.2, max_error
    jobs=[(r,i) for r in range(8) for i in range(256) if not args.fine or (i+5*r)%64==0]
    for r in range(8): data(r,True)
    rows=[]
    with ThreadPoolExecutor(args.workers) as pool:
        for result in pool.map(lambda job:evaluate(job,box,args.fine),jobs):
            rows.extend(result)
    filename=HERE/('box-modes-fine.csv' if args.fine else 'box-modes.csv')
    write(filename,rows)
    print(len(rows),filename,'max coordinate reconstruction error m', max_error,flush=True)

def summary():
    rows=read(HERE/'box-modes.csv')
    global_rows=read(ROOT/'alias/all-finite.csv')
    with np.load(ROOT/'sky/sequences.npz') as sky:
        true_lat=sky['true_site_lat_deg'];true_lon=sky['true_site_lon_deg']
    gids=np.array([int(r['site']) for r in global_rows])
    actual=distance_km(true_lat[gids],true_lon[gids],[float(r['lat']) for r in global_rows],[float(r['lon']) for r in global_rows])
    for r,err in zip(global_rows,actual,strict=True):r['error_km']=err
    assert len(rows)==20480
    info={}
    for method,global_method in [('student-mode','top-student'),('gaussian-mode','top-gaussian-empirical')]:
        info[method]={}
        for n in NS:
            matched=[r for r in rows if r['method']==method and int(r['n'])==n]
            err=np.array([float(r['error_km']) for r in matched]); center=np.array([float(r['center_error_km']) for r in matched])
            stat=dict(n=len(err),mean_km=err.mean(),rms_km=np.sqrt((err**2).mean()),median_km=np.median(err),
                p90_km=np.quantile(err,.9),fraction_better_than_center=np.mean(err<center),
                fraction_within_5_10_20_km=[np.mean(err<=v) for v in [5,10,20]],
                fraction_boundary=np.mean([int(r['boundary']) for r in matched]),
                fraction_corner=np.mean([int(r['corner']) for r in matched]))
            if n>1:
                global_err={(int(r['repeat']),int(r['site'])):float(r['error_km']) for r in global_rows if
                             r['method']==global_method and int(r['n'])==n}
                ge=np.array([global_err[int(r['repeat']),int(r['case'])] for r in matched])
                stat['global_median_p90_km']=np.quantile(ge,[.5,.9]).tolist()
                stat['fraction_bounded_better_than_global']=np.mean(err<ge)
            info[method][n]=stat
    info['center']=dict(mean_km=center.mean(),median_km=np.median(center),p90_km=np.quantile(center,.9),
        rms_km=np.sqrt((center**2).mean()),fraction_within_5_10_20_km=[np.mean(center<=v) for v in [5,10,20]])
    (HERE/'box-modes-summary.json').write_text(json.dumps(info,indent=2)+'\n')
    fine=read(HERE/'box-modes-fine.csv')
    assert len(fine)==320
    key=lambda r:(r['case'],r['repeat'],r['n'],r['method'])
    ordinary={key(r):r for r in rows}
    by_method={}
    for method in ('gaussian-mode','student-mode'):
        pairs=[(r,ordinary[key(r)]) for r in fine if r['method']==method]
        shift=[np.hypot(float(r['east_km'])-float(s['east_km']),float(r['north_km'])-float(s['north_km'])) for r,s in pairs]
        ds=[float(r['score'])-float(s['score']) for r,s in pairs]
        by_method[method]=dict(count=len(pairs),displacement_median_p90_max_km=np.quantile(shift,[.5,.9,1.]).tolist(),
                              score_gain_median_p90_max=np.quantile(ds,[.5,.9,1]).tolist())
    (HERE/'convergence.json').write_text(json.dumps(by_method,indent=2)+'\n')
    print(json.dumps(info,indent=2),json.dumps(by_method,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--workers',type=int,default=4)
    p.add_argument('--fine',action='store_true');p.add_argument('--summary',action='store_true')
    args=p.parse_args()
    if args.summary:summary()
    else:main(args)
