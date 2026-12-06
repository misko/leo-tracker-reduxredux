# Should FULLSAMP07 remain the rooftop trajectory estimator?

**Yes. Keep FULLSAMP07 as the default for one-second captures.** The best particle filter used FULLSAMP07’s own candidate trajectories and matched its median position and velocity discrepancies on every reserved scan. Voting across the candidates added 133 net matching RF signs out of 242,220. That advantage was small enough to disappear within the uncertainty of the control-adjusted comparison. The stronger case for the particle filter is as a parallel estimate of **how confidently each bit can be predicted**. [Matched particle results](pf/RESULTS.md) · [Confidence results](reliability/RESULTS.md)

## What the recordings can establish

The within-clip comparison used 16 signal-bearing one-second rooftop recordings. Ten recordings supplied settings and confidence calibration. Six reserved recordings from separate spacecraft groups supplied the final scores. Each method predicted the same 2,730 randomly held-out physical frames across the six recordings. Model fitting excluded the scored fold. The recordings came from a previously studied corpus, so a subsequent collection would give a stronger test of generalization. [Frozen partition](../20261206-filter-sweep/partition.csv) · [Particle selection protocol](pf/PROTOCOL.md)

A **qualified RF sign** is an axis, bit position and frame for which two readers agree in sign and both have absolute soft score of at least 0.55. The accuracy percentages below count how often the model predicted that sign. Three displaced placements estimate background agreement. Catalogue discrepancies compare the fitted satellite state to a causal two-line element set (TLE) associated using position. That association and orbit-record error both limit how precisely the comparison can establish satellite accuracy. [Reader counts](readers/counts.csv) · [Orbit comparison](../20261206-filter-sweep/inside-pf/RESULTS.md)

## Which method predicted the held-out frames?

FULLSAMP07 fits one satellite trajectory jointly across X, Y and Z using RF evidence from the recording. The extended Kalman filter (EKF) receives a position and velocity fitted separately in each quarter-second. The particle filter (PF) carries several orbital trajectories and can vote separately on each bit. In the refreshed PF, new training frames supply new candidate trajectories at 750 ms for forward prediction and at clip completion for the retrospective fit. [EKF design](ekf/PROTOCOL.md) · [PF design](pf/PROTOCOL.md)

| Method | During clip | Completed clip | Bits 16–42, completed | Bits 0–15, completed | Median 3D velocity difference from causal TLE |
|---|---:|---:|---:|---:|---:|
| FULLSAMP07 | 68.55% | 70.39% | 74.24% | 50.02% | 5.95 m/s |
| Tuned EKF | 67.21% | 67.30% | 67.10% | 50.03% | 5.98 m/s |
| EKF with candidate spread | 67.10% | 67.27% | 66.83% | 50.37% | 5.97 m/s |
| Tuned PF | 67.43% | 69.09% | 71.22% | 50.02% | 5.95 m/s |
| Refreshed PF | 67.70% | 70.45% | 74.23% | 50.26% | 5.95 m/s |

The forward FULLSAMP07 comparison refit the solver using only completed quarters. The table’s TLE column evaluates completed clips. The refreshed PF and FULLSAMP07 both had a median 3D position discrepancy of 5.08 km. The paired 95% interval for the refreshed PF’s lead over FULLSAMP07, after subtracting average agreement at the three wrong placements, ran from −0.014 to +0.171 percentage points. [PF results and paired intervals](pf/RESULTS.md) · [EKF results](ekf/RESULTS.md)

![Target-sign agreement during and after each one-second recording, grouped by bit range](pf/particle-updates.png)

*Figure 1. Most of the PF improvement came from bits 16–42. Bits 0–15 stayed near chance. Each coordinate has LSB 0 and MSB 63.*

## Two kinds of uncertainty

**Which trajectory is plausible?** In 42 of 95 usable quarter/fold fits there were multiple distinct trajectories close to the winning RF score. Adding their position–velocity spread to the EKF’s measurement covariance changed completed-clip agreement by −0.03 percentage points. Its nominal 95% region included 44 of 71 subsequent RF quarter estimates, compared with 43 of 71 for the tuned EKF. These observations overlap across random folds. The nominal ellipse was too narrow to use as a 95% guarantee even for the next RF estimate. [EKF covariance experiment](ekf/RESULTS.md)

**How likely is a predicted bit sign to match a held RF measurement?** Calibration learned separately by bit range reduced the EKF’s Brier score from 0.2201 to 0.2042 relative to a single learned confidence. For the refreshed PF, the raw particle vote scored 0.2405. Calibrating that vote by bit range and vote strength gave **0.1922**, with the same hard bit predictions. The Brier score is the mean squared error of a probability forecast against the observed binary outcome. Lower is better. FULLSAMP07 alone reached 0.1931 using bit-range calibration, giving a useful lower-complexity comparison for future scans. [Calibration table](reliability/summary.csv) · [Paired intervals](reliability/intervals.json)

![Held RF sign agreement by coordinate bit range and probability scores by method](reliability/held-confidence.png)

*Figure 2. The left panel shows actual held-frame agreement from LSB 0 to MSB 63. The right compares a single learned confidence with a confidence learned by bit range. Crosses show raw particle votes.*

Both phase readers use the same recorded IQ. For strong signals on bits 0–15, they agreed on 99.76% of signs at the target and 99.70% one OFDM symbol later. Even two strongly agreeing readings can therefore occur at an unrelated symbol. A calibrated prediction should be labelled “probability of agreement with a qualified RF sign.” Establishing emitted-bit correctness requires independently known payload values. [Reader experiment](readers/RESULTS.md)

## Forecasting through gaps

Both filters include central gravity and Earth rotation inside a clip. Across gaps their propagators also include Earth’s oblateness. On 17 reserved revisits, propagating the last FULLSAMP07 state under orbital gravity produced a median velocity discrepancy of **0.097 m/s against the next RF estimate**. The orbital EKF and PF gave approximately 0.102 m/s. A constant Earth-fixed velocity forecast gave 89.66 m/s. Orbital propagation earned its place for forecasting an already associated satellite across these gaps. These numbers estimate continuity between RF fits and use a different reference from the causal-TLE column above. [Gap results](../20261206-filter-sweep/gap-pf/RESULTS.md) · [Forecast controls](../20261206-filter-sweep/ekf/RESULTS.md)

## Recommendation for the next collection

1. Keep FULLSAMP07 as the published satellite position and velocity estimator. Continue to report held-frame agreement and catalogue discrepancy separately.
2. Evaluate calibrated FULLSAMP07 confidence and the refreshed PF side by side on fresh scans. Record per-bit probabilities, qualified counts and wrong-placement scores for each. The PF is worth its additional computation if its probabilities improve on the simpler calibrated FULLSAMP07 in new spacecraft groups.
3. Retain orbital propagation for forecasts between linked sightings. Check uncertainty-region coverage against the next RF estimate and, when available, an independently validated spacecraft identity and orbit. Publish coordinate uncertainty only with its reference and empirical coverage.
