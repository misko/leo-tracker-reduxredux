# Satellite state uncertainty available from FULLSAMP07

FULLSAMP07 estimates a midpoint ECEF position and velocity for each of four omitted frame folds, then computes acceleration from orbital gravity and Earth rotation. Each fold fits the other three. The training sets overlap. Dividing the spread between four fits by the square root of four would give an unjustified uncertainty reduction.

## What to extract

1. Read the per_fold entries for the clock in full/fullsamp07.json. For each successful fold extract position_m, velocity_mps, acceleration_mps2, source, eligible_sources, and candidate_scores in candidate_order. The coordinates in these records belong to the selected trajectory per fold. Missing-fold status is explicit. Station recording `20261206T000247Z-03` contains these fields on both scored clocks. The station release supplies the full recording product and the corresponding production solver. [Archived extraction and release paths](../../../REPRODUCING.md)
2. For alternative coordinates, obtain the full candidate-state archive or replay the two matched RF-reader tensors and run the same fit with each original frame fold omitted. Keep each eligible trajectory's six components together. The scores combine RF and orbital selection criteria. Mapping the scores to probabilities and estimating a state-error covariance both require additional assumptions. [Archived site-aware hypotheses](native-candidates.csv) · [Site-blind inputs and replay](../../../blind-state/RESULTS.md)
3. For an unknown receiver use the matching receiver-blind refit. The production satellite prior uses site visibility, station-centered component bounds and a historical shell-height preference that contain information about this particular roof. Here the 102 historical site-aware alternatives serve as a comparator. The receiver likelihood uses the 98 site-blind alternatives. All six clocks retained four successful folds.

## Spread from the RF fit

Write \(s_{fk}=(p_{fk},v_{fk})\) for the midpoint state for family \(k\) in fold \(f\). Exact duplicate states within a fold share one entry. In this sensitivity experiment the four folds receive equal mass, and the weights of eligible distinct states within each fold are proportional to \(\exp(16\,J_{fk})\), with \(J\) the previous study's training score. This convention measures how strongly alternative RF-supported states affect the downstream result. A mixture over separate states preserves ambiguities of hundreds of kilometres. A moment matrix is also available; its mean may fall between candidate orbits.

| Receiver-blind recording (UTC label) | Distinct fold/family entries | Maximum fold-winner displacement from their componentwise median | Weight at >100 km from that median |
|---|---:|---:|---:|
| 054107Z-02 | 22 | 0.125 mm | 6.36% |
| 055955Z-01 | 17 | 0.632 mm | 10.86% |
| 111638Z-02 | 13 | 0.356 mm | 16.28% |
| 122647Z-01 | 15 | 0.051 mm | 0 |
| 151721Z-03 | 12 | 0.368 mm | 0 |
| 172554Z-01 | 19 | 0.127 mm | 1.99% |

The fifth recording illustrates common error. All four winning positions clustered to submillimetre scale. Their median discrepancy from the previously associated causal TLE was 9.12 km. Repeated fits of a shared frame roster cannot reveal a common offset on their own. [Spread by recording](spread-by-recording.csv) · [Original six-clock checks](../../../blind-state/diagnostics.csv)

## Common position and velocity error

Ten disjoint development spacecraft groups supply paired discrepancies \(e_d=(\delta p_R,\delta p_T,\delta p_N,\delta v_R,\delta v_T,\delta v_N)\), defined as the RF trajectory minus the associated causal TLE trajectory at their matched time nearest the midpoint. This empirical sensitivity includes radio ambiguity, timing, catalog and association errors. Across donors the population standard deviations in radial, along-track and orbit-normal components were **0.683, 5.669 and 0.457 km** for position and **6.210, 0.750 and 0.317 m/s** for velocity. The along-track position and radial velocity residuals had correlation **−0.997**. The mean along-track discrepancy was **−3.389 km**. Ten donor trajectories give limited information about tails and global transfer. [Paired donor discrepancies](transfer-residuals.csv) · [Moments and correlations](summary.json)

For RF state \(s_{fk}\) construct the local orbital frame \(B_{fk}=[\hat R,\hat T,\hat N]\) in ECEF components. Radial follows \(p\), orbit normal follows \(p\times(v+\Omega\times p)\), and along-track follows \(\hat N\times\hat R\). Transfer the complete donor to obtain

\[
p_{fkd}=p_{fk}-B_{fk}\delta p_d,\qquad
v_{fkd}=v_{fk}-B_{fk}\delta v_d.
\]

The velocity discrepancy is an ECEF velocity difference expressed along the RTN axes. Recompute each corrected \(a_{fkd}\) using the same ECEF gravity and rotation model. Each of the ten donors has conditional mass \(1/10\), so each clip's mixture sums to one. The subtraction uses the recorded RF-minus-reference sign. This yields 980 paired states. The ten donors represent alternative common errors shared by all frames of a single clip. Applying their full discrepancies in addition to mode spread is a sensitivity calculation which may count some RF error twice. The signed transfers and their apparent bias depend on the chosen reference population. [Expanded states](blind-candidate-plus-transfer.csv) · [Full 9×9 moment matrices](moment-matrices.csv)

The state and frame-timing measurements originate from the same burst. Combining these uncertainty sources independently is a modeling assumption. Transferring common along-track timing error and independently applying a second common epoch shift may double-count timing uncertainty. Local frame-fit error and absolute UTC error have different roles.

## Check of the local root approximation

On the original 256 synthetic sites, keep true range rate and range acceleration fixed and replace each satellite state by its one archived RF-like perturbed state. Preserve the true acceleration model at zero perturbation by adding only the difference in modeled acceleration at the two states. For a truth-side root on the Earth's surface, use local east/north axes and solve \(J_r\,\Delta r_{\rm EN}=-J_s\,\Delta s\). Then independently solve the exact WGS84 quartic again for the perturbed satellite. Select the synthetic truth-side branch for this diagnostic through the orientation of the two measurement gradients; the two unperturbed visible roots had opposite orientations in every two-root case.

**251 of 256** retained the truth-side root. Its displacement had a median of **4.685 km** and a 90th percentile of **11.337 km**. The vector discrepancy between the exact displacement and the tangent prediction was **2.75 m median, 22.57 m at the 90th percentile and 1.10 km maximum**. Five had zero above-horizon roots. Four of those five were within the preselected near-tangent classification \(|\sin\angle(\nabla g,\nabla h)|<0.1\). Five cases in total met that classification. The comparison isolates the sensitivity to satellite-state error, assumes knowledge of the correct branch during assessment, and adds no timing noise or clock error. [256-case comparison](global-check-by-case.csv) · [Summary](global-check.json) · [Calculation](global-check.py)

## Reproduction

Run the [export](export.py) with the project's Python environment. It verifies the two RF archive bytes against their input SHA-256 digests, reproduces every archived protected winning state from its family index, checks all 24 blind and 24 site-aware fold weights, validates RTN basis orthogonality, and checks the original orbital accelerations before transferring donor errors. No rooftop coordinate or target TLE enters the donor transport.
