"""Observed geometric rate differences across the full bounded receiver prior."""
import json
import numpy as np
from study import BOX,HERE,coords,geometrical_residual,load

def main():
    spread=[]
    with np.load(BOX/'boxes.npz') as box:
        en=np.linspace(-25.,25.,5)
        ee,nn=np.meshgrid(en,en)
        for rep in range(8):
            pos,vel,acc,t,y,scatter,df,_,_=load(rep)
            for i in range(256):
                grid=coords(box['center_lat'][rep,i],box['center_lon'][rep,i],ee.ravel(),nn.ravel())
                signals=-geometrical_residual(grid,pos[i],vel[i],acc[i],np.zeros((16,2)))
                spread.extend(np.ptp(signals,axis=0))
    x=np.array(spread)
    values=dict(events=len(x),surface_samples=25,full_box_rate_span_mps_p10_p50_p90=np.percentile(x[:,0],[10,50,90]).tolist(),
                full_box_accel_span_mps2_p10_p50_p90=np.percentile(x[:,1],[10,50,90]).tolist(),
                student_core_scale=np.sqrt(np.diag(scatter)).tolist())
    (HERE/'contrast.json').write_text(json.dumps(values,indent=2)+'\n')
    print(json.dumps(values))
if __name__=='__main__':main()
