# RF-only range-rate evidence from six one-second windows

A quadratic fit to the blind preamble arrival times resolves changes in the apparent rate within each clip. At a fixed frame index, the arrival residual is the measured start sample minus 80,000 times the frame number, converted to nanoseconds at 60 MS/s. We fit that residual against measured time and evaluate its first and second derivatives at 0.5 seconds. The inputs come from each scan's hash-verified velocity diagnostics. The RF measurement uses no site coordinates, catalogue, TLE or position fit. The original six clocks were selected for a previous study using catalogue-associated data.

The empirically supported convention here is rate = −c_light × residual slope and acceleration = −c_light × residual curvature when residuals are expressed in seconds. Positive geometric range rate means receding. Apparent rate also contains receiver and satellite timing bias, and its derivative contains clock drift. The opposite sign follows from a model of propagation delay alone, and disagreed with the independently identified calibration cohort on 77 of 81 raw signs. The empirical sign and bias are properties of these observations and require validation when transferred. The symbol c_light is the exact speed of light. No estimated RF-dependent coefficient enters these derivatives.

| Window | Anchors | Apparent midpoint rate (m/s) | Rate change per second (m/s²) | Sampling-only 95% interval (m/s²) |
|---|---:|---:|---:|---:|
| 054107Z-02 | 289 | −1,931 | +70.3 | 56.9–94.1 |
| 055955Z-01 | 316 | +938 | +83.6 | 80.1–87.3 |
| 111638Z-02 | 483 | −3,293 | +82.1 | 72.8–87.3 |
| 122647Z-01 | 420 | −4,330 | +53.8 | 48.9–57.5 |
| 151721Z-03 | 566 | +608 | +88.6 | 85.6–91.3 |
| 172554Z-01 | 645 | −108 | +112.4 | 109.8–115.0 |

All measurements bracket the midpoint. The block bootstrap resamples 25-slot clusters, estimates the full 2×2 covariance of rate and slope, and reproduces each archived point estimate and marginal 95% interval. The within-clip rate standard errors span 0.19–0.47 m/s and slope standard errors 1.34–10.39 m/s². The cubic sensitivity changes the first clip's inferred midpoint acceleration to 89.7 m/s² and changes the other five by less than 1.6 m/s². Carrier phase provides an independent kind of measurement with common clock errors. In the 054107Z-02 clip the preamble, cyclic-prefix and timing slopes correspond to 4.1, 37.0 and 70.3 m/s², respectively. Carrier levels and slopes can include oscillator offsets and drift. Differential frame timing supplied the most repeatable one-second acceleration in this archive.

![Relative range rate for the six clips](within-second-rates.png)

An earlier calibration with 81 independently identified clocks from 75 spacecraft estimated +312.96 m/s for this radio's timing-rate correction under the empirical sign. On 160 earlier one-second clocks from 132 other candidate spacecraft we checked this offset and the uncorrected slope against orbit geometry at the known rooftop. After grouping by spacecraft the absolute level discrepancy had a median of 127 m/s, a 90th percentile of 342 m/s and a 95th percentile of 1,465 m/s. Slope discrepancy had a median of 4.87 m/s², a 90th percentile of 21.22 m/s² and a 95th percentile of 30.49 m/s². The unknown-offset scenario requires no absolute-rate calibration. A Gaussian slope floor of 12.90 m/s² reproduces the historical 90th percentile before adding clip-specific fitting uncertainty. Treat its tails and any resulting map probabilities as conditional on this noise model. If arbitrary constant and linear clock drift are allowed, both geometric constraints can be absorbed.

[Measurements and covariance](rates.csv) · [Historical checks](calibration.json) · [Reproduction](replay.py) · [Joint error donors](../global256/NOISE.md)
