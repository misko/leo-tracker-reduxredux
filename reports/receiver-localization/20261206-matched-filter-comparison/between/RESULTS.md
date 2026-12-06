# Particle tracking across one-second rooftop captures

The sample contains 50 matched revisits, 199 linked random folds and 23,047 physical held frames. The gaps between capture midpoints ranged from 4.84 to 44.01 seconds. The median gap was 9.86 seconds. Sixteen fold links carried a posterior from an earlier revisit into a third visit. Both particle methods used earlier RF estimates and rotating-Earth gravity to cross the gap. The receiving station's original timestamp and the candidate orbit were fixed. Spacecraft associations in this sample used position and remain conditional.

| Stage and method | Difference from next RF midpoint, position | Difference from next RF midpoint, velocity | Median 3D position discrepancy vs. candidate TLE across held frames | Median 3D velocity discrepancy | Agreement on qualified held coordinate signs |
|---|---:|---:|---:|---:|---:|
| Before update, six-state PF | 14.49 m | 0.097 m/s | 3,175 m | 3.794 m/s | 62.69% |
| Before update, direct carrier PF | 14.49 m | 0.097 m/s | 3,175 m | 3.794 m/s | 62.67% |
| After update, six-state PF | 20.59 m | 0.047 m/s | 3,149 m | 4.294 m/s | 62.99% |
| After update, direct carrier PF | 20.47 m | 0.489 m/s | 3,164 m | 4.516 m/s | 63.44% |
| After update, EKF with the same six-state observations | 7.61 m | 0.047 m/s | 3,161 m | 4.288 m/s | 63.16% |
| Current FULLSAMP07 on the returning burst | — | — | 3,146 m | 4.054 m/s | 70.51% |

One six-state particle-filter update used 4,096 particles and the same likelihood covariance as the EKF. Repeating it with a second random scramble gave a post-update TLE discrepancy of 3,173 m and 4.270 m/s, with 63.03% held sign agreement. Across the 46 linked cycle and candidate-spacecraft clusters, the estimated PF-minus-EKF difference was −0.17 percentage points with a 95% interval from −0.39 to +0.04. The interval for the difference between their median velocity discrepancies ran from −0.049 to +0.031 m/s. The difference from FULLSAMP07's held sign agreement is much larger at −7.52 percentage points, with a 95% interval from −8.07 to −7.00. The median effective particle count after the six-state update was 1,332, with six folds below ten.

The direct carrier model updates the weights of propagated position/velocity hypotheses against training-frame coordinate bits. Its finite bank lacks candidate birth during the later burst. The weighted vote gained 0.77 percentage points on held signs when later payload data arrived. The resulting agreement reached 63.44%. Deploying a larger or rejuvenated bank would require a new paired measurement.

The forecast comparisons use already matched sightings. The comparison with the next RF fit measures consistency between sightings. The causal TLE comparison also includes orbital and state epoch uncertainty. No independent RF positions were available in the gaps.

The [per-scan scores](scans.csv), [physical fold forecasts](fold-states.csv), [interior-gap state PF forecasts](gap-path.csv), [TLE and sign summary](summary.json), [paired verification and uncertainty](paired-check.json), and [frozen protocol](PROTOCOL.md) document the trial.
