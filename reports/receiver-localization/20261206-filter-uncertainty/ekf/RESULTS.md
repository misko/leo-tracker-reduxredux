# What eligible RF trajectories add to the EKF

The previous tuned EKF gave the best control-adjusted development score, ahead of all six covariance variants. Among the variants, the development scans selected disagreement among near-tied trajectories with a covariance scale of 0.25 for forward prediction and 1 for the completed-clip smoother. Both profiles kept the original state measurement and the same orbital dynamics. Every replayed quarter winner reproduced its archived value exactly. The baseline reproduced every target and wrong-placement hit count for every scan.

| Measurement on six reserved clips | Tuned EKF | EKF with candidate spread | FULLSAMP07 |
|---|---:|---:|---:|
| Forward held-sign agreement | 67.21% | 67.10% | 68.55% |
| Completed-clip held-sign agreement | 67.30% | 67.27% | 70.39% |
| Completed-clip bit 16–42 agreement | 67.10% | 66.83% | 74.24% |
| Completed-clip bit 0–15 agreement | 50.03% | 50.37% | 50.02% |
| Completed-clip median 3D position difference versus candidate TLE | 5,077.29 m | 5,077.28 m | 5,077.29 m |
| Completed-clip median 3D velocity difference versus candidate TLE | 5.98 m/s | 5.97 m/s | 5.95 m/s |

All comparisons use the same 2,730 randomly held frames and 242,220 qualified RF signs. The scan-paired 95% interval for the change in target agreement was −0.24 to +0.06 percentage points forward and −0.22 to +0.23 after completion. Held signs support similar overall performance for the two EKFs in these recordings.

Of 95 independently trained quarter/fold estimates, 42 supplied multiple distinct eligible trajectories within 0.01 of the winning score. Incorporating their measured spread into the full 6D covariance placed 43/71 forward RF innovations inside the nominal 95% ellipsoid under the selected forward profile and 44/71 under the completed-clip profile. The tuned EKF covered 43/71. Nine proposed updates exceeded the original physical admission gate in all three runs. The resulting covariance remains overconfident for anticipating the next RF quarter fit on this corpus. Shared data across folds and the conditional spacecraft associations limit absolute accuracy claims.

[Design](PROTOCOL.md) · [Screen and confirmation statistics](summary.json) · [Per-recording results](per-scan.csv) · [Archived FULLSAMP07 comparison](../../20261206-filter-sweep/inside-pf/confirmation.csv)
