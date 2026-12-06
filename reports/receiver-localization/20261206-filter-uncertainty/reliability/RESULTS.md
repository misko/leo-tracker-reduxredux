# Bit confidence on reserved RF frames

Models developed on ten recordings were checked on six reserved spacecraft groups. The comparison used 2,730 common held frames with 242,220 qualified target signs. All three forecast baselines reproduced every archived target and misplaced-control hit count on each of the sixteen recordings. Confidence was learned from development recordings only.

| Completed-clip estimator | Held sign agreement | Brier score with one learned rate | Brier score using bit range |
|---|---:|---:|---:|
| FULLSAMP07 | 70.39% | 0.2085 | 0.1931 |
| EKF | 67.30% | 0.2201 | 0.2042 |
| Particle filter | 69.09% | 0.2136 | 0.1976 |
| Particle filter refreshed from completed-fold FULLSAMP07 candidates | 70.45% | 0.2083 | 0.1931 |

The particle vote used directly as a probability scored 0.2982. Conditioning on the bit range and the particle vote gave 0.1974. Lower Brier scores mean more accurate predicted probabilities for the observed signs. This calibration keeps each predicted binary value fixed. Held outcomes come from qualified same-IQ readers. They quantify repeatable RF evidence for the forecast.

After the candidate refresh experiment finished, a follow-up applied this same development-trained calibration to the completed-clip particle population selected in that experiment. Its native Brier score of 0.2405 fell to 0.1922 when the calibrator used bit range and particle vote. The paired recording-bootstrap interval for the change was −0.0567 to −0.0422. Its original target and all three wrong-placement agreement counts were reproduced on all sixteen recordings. This follow-up reuses the same six reserved groups.

For the tuned PF, the 0–15, 16–27 and 28–42 ranges achieved 50.02%, 62.07% and 78.31% agreement. For the EKF these ranges reached 50.03%, 57.40% and 74.60%. Across the three wrong placements the pooled model means were within 0.14 percentage points of chance. The three paired recording-bootstrap intervals for changes in Brier score from adding knowledge of the bit range all excluded zero. The six confirmation recordings have been used for prior research.

The second experiment weighted individual carriers by the target-specific prediction skill of FULLSAMP07 on development scans. The PF scored 69.090% at baseline, 69.101% using weighted bits 16–42, 69.057% using all bits with equal weight, and 69.091% using all bits with learned weights. All three paired intervals for the change in agreement included zero.

[Comparison figure](held-confidence.png) · [All methods](summary.csv) · [Per-band agreement](per-band.csv) · [Paired intervals](intervals.json) · [Protocol](PROTOCOL.md)
