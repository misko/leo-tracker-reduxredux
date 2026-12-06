# EKF settings on the rooftop recordings

The sweep evaluated 41 settings on the fixed physical-frame folds. Settings were selected using ten development scans inside clips and 33 development revisits between clips. The reserved evaluation included six clips and 17 revisits. The baseline reproduced every per-scan qualified match count at the target and all three control placements. [Protocol](PROTOCOL.md) · [Configurations](configs.csv) · [Grouped scores](group-results.csv)

| Confirmation measure | Baseline EKF | Development-selected EKF | FULLSAMP07 comparison |
|---|---:|---:|---:|
| Forward within-clip sign agreement | 66.67% | 67.21% | 68.55% |
| Completed-clip sign agreement | 66.64% | 67.30% | 70.39% |
| Completed-clip velocity discrepancy from causal TLE | 7.23 m/s | 5.98 m/s | 5.95 m/s |
| Gap forecast velocity discrepancy from next RF fit | 0.102 m/s | 0.102 m/s | 0.677 m/s with local acceleration, 0.097 m/s with orbital gravity |
| Sign agreement after the target recording returned | 63.51% | 65.17% | 71.86% |

All three comparisons involving received samples favored multiplying the predicted covariance by 16 and keeping the original noise floors of 30 m, 3 m/s and 0.05 m/s². This gives greater weight to the newest observation. Forward-only FULLSAMP07 uses an experimental refit on completed quarters. The completed-clip and after-return FULLSAMP07 rows use its standard fit. The gap selector chose 300 m, 3 m/s and 5 m/s². Its median forecast velocity discrepancy equalled the baseline on confirmation. The linear-motion control at the original noise settings reached 89.66 m/s over the same gaps. [Confirmation statistics and uncertainty](summary.json) · [Inflation plot](covariance-inflation.png)

The sweep edge prompted a separate development-only replay. Increasing the multiplier from 16 to 64, 256 and 4,096 raised after-return agreement from 64.39% to 65.24%, 66.16% and 67.95%. Reading the returning FULLSAMP07 measurement directly gave 69.70% on these same scans. The corresponding forward within-clip sequence was 67.90%, 68.06%, 68.17% and 68.43%, approaching 68.49% from the most recent quarter fit alone. For the offline smoother, the sequence was 68.12%, 68.62%, 69.08% and 69.56%, approaching 69.95% for the independent same-quarter fit. The initial configuration selection was frozen before this extension. [Development-only sensitivity](boundary-development.json)

The within-clip EKF includes central gravity, Earth rotation and relative sample-counter timing. The across-clip propagation includes the Earth's J2 term and the shared timing uncertainty from the original host timestamps. Candidate spacecraft were associated using position, so the causal TLE evaluation is conditional. The comparison used the existing archived radio measurements.
