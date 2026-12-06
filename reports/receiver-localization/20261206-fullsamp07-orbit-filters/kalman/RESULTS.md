# Testing an orbital Kalman filter across rooftop scans

The frozen causal-orbit comparison contains 222 recordings with 228 eligible clocks. A forward-only comparison found 54 repeat scans across 50 candidate spacecraft. Their 24,602 held frames retained their original random fold assignments. Each fold linked its training trajectory to an earlier trajectory using position and velocity. All 214 accepted fold links agreed with the archived spacecraft candidate when checked afterward. The median gap was 9.86 seconds and the range was 4.84 to 44.01 seconds. These are position-based candidate associations. None of the selected clocks had independent spacecraft ID confirmation.

| Estimator | Median 3D position difference from causal TLE | Median 3D velocity difference | Held target sign agreement | Agreement for bits 16–42 |
| --- | ---: | ---: | ---: | ---: |
| FULLSAMP07 | 2,771.25 m | 3.7055 m/s | 70.36% | 74.18% |
| Orbit filter updating position and velocity | 2,770.42 m | 3.7102 m/s | 63.20% | 57.75% |
| Keep midpoint position and update velocity | 2,771.25 m | 3.7102 m/s | 68.34% | 69.60% |

Each scan contributes equally to the orbit statistics. Sign agreement pools qualified observations from both bounded readers on their shared frames. All three false placements remained near 50%, and bits 0–15 were near 50% for every estimator. In 4,000 bootstrap resamples of 50 connected satellite and acquisition-cycle groups, the 95% interval for full-filter minus baseline median position difference was −2.73 to +48.09 m. The interval for median velocity difference was −0.0534 to +0.0540 m/s, and for the sign-agreement change it was −7.73 to −6.57 percentage points.

### Prediction across gaps

A second calculation tests where dynamics can help. Each model propagated the previous scan's fold-specific RF state to the next midpoint before reading the next scan's state. We measured its disagreement with the independent FULLSAMP07 estimate on the next scan, conditional on the same 54 successful track associations.

| Propagation model | Median position disagreement | Median velocity disagreement |
| --- | ---: | ---: |
| Constant Earth-fixed velocity | 384.42 m | 77.50 m/s |
| Continue the preceding FULLSAMP07 acceleration | 19.78 m | 0.504 m/s |
| Earth gravity, J2 and rotating-frame terms | 12.96 m | 0.093 m/s |

These relative differences support using dynamics to place the next search near an expected RF trajectory. The comparison cannot establish absolute spacecraft position or the chance of reacquiring a previously unidentified signal. Error shared between adjacent scans or in their causal orbit can persist through propagation.

The scripts, per-scan measurements and inputs are identified in [the protocol](PROTOCOL.md), [the state and RF comparison](run.py), [the gap comparison](coast.py), [the filter distributions](paired-filter-effects.png) and [the group-bootstrap summary](paired-bootstrap.json).
