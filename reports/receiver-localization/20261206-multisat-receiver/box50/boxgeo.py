"""WGS84 exponential-map boxes in local east/north kilometres."""
from pathlib import Path
import numpy as np
from pyproj import Geod

HERE = Path(__file__).resolve().parent
GEOD=Geod(ellps='WGS84')

def forward(lat,lon,east_km,north_km):
    lat,lon,east,north=np.broadcast_arrays(lat,lon,east_km,north_km)
    shape=lat.shape
    az=np.degrees(np.arctan2(east,north))
    out_lon,out_lat,_=GEOD.fwd(lon.ravel(),lat.ravel(),az.ravel(),(1000*np.hypot(east,north)).ravel())
    return np.asarray(out_lat).reshape(shape),np.asarray(out_lon).reshape(shape)

def distance_km(lat1,lon1,lat2,lon2):
    a,b,c,d=np.broadcast_arrays(lat1,lon1,lat2,lon2)
    _,_,dist=GEOD.inv(b.ravel(),a.ravel(),d.ravel(),c.ravel())
    return np.asarray(dist).reshape(a.shape)/1000

def make_boxes():
    sky=np.load(HERE.parent/'sky/sequences.npz')
    true_lat=np.tile(sky['true_site_lat_deg'],(8,1))
    true_lon=np.tile(sky['true_site_lon_deg'],(8,1))
    rng=np.random.default_rng(501620261206)
    east,north=rng.uniform(-25,25,(2,8,256))
    length=np.hypot(east,north)
    heading=np.degrees(np.arctan2(east,north))
    reverse=heading+180
    # Solve for the starting bearing at truth whose final reverse bearing at
    # the box center matches the drawn east/north offset exactly.
    for _ in range(20):
        clon,clat,back=GEOD.fwd(true_lon,true_lat,reverse,1000*length)
        correction=(heading-back+180)%360-180
        if np.max(np.abs(correction))<1.e-10: break
        reverse+=correction
    restored_lat,restored_lon=forward(clat,clon,east,north)
    maximum=float(np.max(distance_km(restored_lat,restored_lon,true_lat,true_lon)))
    assert np.isfinite(maximum) and maximum<1e-7,maximum
    np.savez_compressed(HERE/'boxes.npz',center_lat=clat,center_lon=clon,truth_east_km=east,
                        truth_north_km=north,seed=501620261206,half_width_km=25.)
    print('Max center-to-hidden-coordinate reconstruction error in metres',maximum*1000)
    print('Empirical box-center distance p50/p90 and rms, km',np.percentile(length,[50,90]),np.sqrt(np.mean(length**2)))
if __name__=='__main__':make_boxes()
