"""Earth-surface likelihood for range rate and its time derivative in one recording."""
import argparse
import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent
A = 6378137.
E2 = 1 - (1-1/298.257223563)**2
OMEGA = 7.292115e-5
ROT = np.array([[0,-OMEGA,0],[OMEGA,0,0],[0,0,0]])
MU = 3.986004418e14
LIGHT = 299792458.
RATE_BIAS_SD = LIGHT*1e-6


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def write(path, rows):
    with path.open("w") as f:
        w=csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def surface(lat, lon):
    lat,lon=np.broadcast_arrays(np.deg2rad(lat),np.deg2rad(lon))
    cl,sl=np.cos(lat),np.sin(lat)
    up=np.stack((cl*np.cos(lon),cl*np.sin(lon),sl),axis=-1)
    n=A/np.sqrt(1-E2*sl**2)
    return n[...,None]*up*np.array([1.,1.,1.-E2]),up


def accel(p,v):
    return -MU*p/np.linalg.norm(p)**3-2*ROT@v-ROT@ROT@p


def geometry(r,p,v,a):
    delta=p-r
    d=np.linalg.norm(delta,axis=1)
    n=delta/d[:,None]
    g=n@v
    an=n@a
    tv=v-g[:,None]*n
    vsq=(tv*tv).sum(1)
    h=an+vsq/d
    gp=tv/d[:,None]
    da_dp=-MU*(np.eye(3)-3*np.outer(p,p)/(p@p))/np.linalg.norm(p)**3-ROT@ROT
    hp=(a-an[:,None]*n)/d[:,None]-(2*g[:,None]*tv+vsq[:,None]*n)/(d*d)[:,None]+n@da_dp
    hv=2*gp+n@(-2*ROT)
    return g,h,gp,n,hp,hv


class Grid:
    def __init__(self,step):
        self.step=step
        self.lat=np.arange(-90+step/2,90,step)
        self.lon=np.arange(-180+step/2,180,step)
        self.shape=len(self.lat),len(self.lon)
        xyz,up=surface(self.lat[:,None],self.lon[None,:])
        self.r=xyz.reshape(-1,3)
        self.up=up.reshape(-1,3)
        # Integrate the WGS84 patch exactly in latitude using u = sin(phi).
        u=np.sin(np.deg2rad(np.arange(len(self.lat)+1)*step-90))
        e=np.sqrt(E2)
        primitive=(u/(1-E2*u*u)+np.arctanh(e*u)/e)/2
        area=(A*A*(1-E2)*np.diff(primitive)*np.deg2rad(step))/1e6
        self.area=np.repeat(area,len(self.lon))
        self.tangent=(self.r*self.up).sum(1)


@dataclass(frozen=True)
class Scenario:
    name:str
    obs:str
    sd_position:float=5000.
    sd_velocity:float=20.
    bias_sd:float=RATE_BIAS_SD
    drift_floor:float=15.
    mixed_sign:bool=False


SCENARIOS=[
    Scenario("horizon","none"),
    Scenario("rate","rate"),
    Scenario("slope","slope"),
    Scenario("both","both"),
    Scenario("slope-sign-unknown","slope",mixed_sign=True),
    Scenario("both-sign-unknown","both",mixed_sign=True),
    Scenario("slope-clock-drift","slope",drift_floor=50.),
    Scenario("both-clock-drift","both",drift_floor=50.),
    Scenario("both-ephemeris-tight","both",0.,0.),
    Scenario("both-ephemeris-wide","both",25000.,100.),
]


def candidate_list(rows):
    liststate=[]
    for row in rows:
        vec=lambda prefix,unit:np.array([float(row[f"{prefix}{axis}_{unit}"]) for axis in "xyz"])
        liststate.append((float(row["weight"]),vec("","m"),vec("v","mps"),vec("a","mps2")))
    assert np.isclose(sum(s[0] for s in liststate),1.)
    return liststate


def geometry_errors(gp,gv,hp,hv,pos,vel):
    dot=lambda x,y:np.einsum("ij,ij->i",x,y)
    return (pos**2*dot(gp,gp)+vel**2*dot(gv,gv),
            pos**2*dot(hp,hp)+vel**2*dot(hv,hv),
            pos**2*dot(gp,hp)+vel**2*dot(gv,hv))


def likelihood(s,g,h,variances,rate):
    vg,vh,cross=variances
    vg=vg+rate["se_rate_mps"]**2+s.bias_sd**2
    vh=vh+rate["se_accel_mps2"]**2+s.drift_floor**2
    cross=cross+rate["cov_rate_accel"]
    density=0.
    signs=[1.,-1.] if s.mixed_sign else [1.]
    for sign in signs:
        dg=sign*rate["rate_mps"]-g
        dh=sign*rate["accel_mps2"]-h
        if s.obs=="slope":
            value=np.exp(-.5*dh**2/vh)/np.sqrt(vh)
        elif s.obs=="rate":
            value=np.exp(-.5*dg**2/vg)/np.sqrt(vg)
        else:
            det=vg*vh-cross**2
            assert np.all(det>0)
            quad=(vh*dg*dg-2*cross*dg*dh+vg*dh*dh)/det
            value=np.exp(-.5*quad)/np.sqrt(det)
        density+=value/len(signs)
    return density


def infer(grid,states,rate,scenarios):
    density={s.name:np.zeros(len(grid.area)) for s in scenarios}
    for w,p,v,a in states:
        if w<=0: continue
        ids=np.flatnonzero(grid.up@p>grid.tangent)
        if not len(ids): continue
        g,h,gp,gv,hp,hv=geometry(grid.r[ids],p,v,a)
        noise={}
        for s in scenarios:
            if s.obs=="none":
                density[s.name][ids]+=w
                continue
            key=(s.sd_position,s.sd_velocity)
            if key not in noise:
                noise[key]=geometry_errors(gp,gv,hp,hv,*key)
            density[s.name][ids]+=w*likelihood(s,g,h,noise[key],rate)
    return density


def hpd(grid, density):
    support=np.flatnonzero(density>0)
    order=support[np.argsort(-density[support])]
    ds=density[order]
    areas=grid.area[order]
    cdf=np.cumsum(ds*areas)
    mass=cdf[-1]
    cdf/=mass
    cumulative_area=np.cumsum(areas)
    stats={}
    for frac in (.5,.9):
        j=np.searchsorted(cdf,frac)
        area=np.interp(frac,np.r_[0.,cdf],np.r_[0.,cumulative_area])
        stats[f"area{round(frac*100)}_km2"]=float(area)
        stats[f"cut{round(frac*100)}"]=float(ds[j]/mass)
    return density/mass,stats


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--step",type=float,default=.25)
    parser.add_argument("--rates",type=Path,default=OUT/"rates"/"rates.csv")
    parser.add_argument("--save-maps",action="store_true")
    args=parser.parse_args()
    grid=Grid(args.step)
    output=OUT/f"grid-{args.step:g}"
    output.mkdir(exist_ok=True)
    fit=read(OUT/"blind-state/candidates.csv")
    rates=read(args.rates)
    table=[]
    for row in rates:
        rec=row["recording"]
        states=candidate_list([d for d in fit if d["recording"]==rec and d["clock"]==row["clock"]])
        values={k:float(row[k]) for k in ("rate_mps","se_rate_mps","accel_mps2","se_accel_mps2","cov_rate_accel")}
        density=infer(grid,states,values,SCENARIOS)
        named={}
        for key,ds in density.items():
            normalized,stats=hpd(grid,ds)
            table.append(dict(recording=rec,clock=row["clock"],scenario=key,**stats))
            if args.save_maps:
                named[key]=normalized.reshape(grid.shape).astype("f4")
        if named:
            np.savez_compressed(output/(rec+".npz"),lat=grid.lat,lon=grid.lon,**named)
        print(rec,flush=True)
    write(output/"areas.csv",table)


if __name__=="__main__": main()
