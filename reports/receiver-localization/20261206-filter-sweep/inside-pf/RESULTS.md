# Particle filtering inside a one-second rooftop recording

The sweep compared 33 configurations on ten development scans. Each configuration retained the original random physical-frame folds and compared its predictions on the same slots. The selected profiles then ran on six withheld scan groups, covering 2,730 frames and 242,220 qualified signs. Both started with 48 training frames and regenerated candidate trajectories once 192 training frames had arrived. For forward estimation, the refreshed bank covered 2,013 held frames. The other 717 received forecasts from the 48-frame bank. The offline smoother could use the final bank throughout the clip. The selected likelihood multipliers were 8 for forward filtering and 2 for smoothing. [Protocol](PROTOCOL.md) · [Development sweep](development.csv)

| Confirmation model | Forward XYZ sign agreement | Offline XYZ sign agreement | Forward 3D velocity discrepancy | Offline 3D velocity discrepancy |
|---|---:|---:|---:|---:|
| Previous PF | 62.75% | 62.80% | 44.93 m/s | 41.40 m/s |
| Tuned PF | 67.43% | 69.09% | 6.80 m/s | 5.95 m/s |
| FULLSAMP07 | 68.55% | 70.39% | 5.95 m/s | 5.95 m/s |

The forward FULLSAMP07 benchmark fits only completed quarters. Offline FULLSAMP07 uses its full training complement. Velocity discrepancies compare the three-component vector against each scan’s previously selected causal orbital candidate at its original timestamp. Median position discrepancies for both tuned PF and FULLSAMP07 were 5.08 km after the full clip. The lowest 16 bits stayed close to chance. Agreement at the three misplaced controls stayed near 50%. Exact archived PF baseline counts and numerical velocity and position discrepancies were recovered on all original matched frames. [Confirmation metrics](confirmation.csv) · [Uncertainty](summary.json)

The orbital particles use the station-frame central-gravity acceleration, centrifugal acceleration, and Coriolis acceleration in a short-arc quadratic expansion. With the same refreshed candidates and filter settings, replacing that propagation by straight-line motion dropped forward sign agreement from 67.43% to 64.60% and offline agreement from 69.09% to 65.37%. With orbital propagation and particle weights frozen, agreement was 67.15% forward and 68.91% offline. Regenerating candidates from additional RF observations accounted for most of the observed improvement. [Matched force and weighting controls](force-and-weight-controls.json)
