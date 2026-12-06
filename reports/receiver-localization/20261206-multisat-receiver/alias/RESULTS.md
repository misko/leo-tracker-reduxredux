# Receiver error when multiple RF satellite trajectories fit one second

Across 256 simulated surface sites, the median location error using 16 distinct satellites was **53 km** with a Gaussian fitted to the rooftop residual covariance and **25 km** with the heavy-tailed Student model. Each used the single highest-weight satellite trajectory from every recording. Including all the RF trajectories gave a **25 km median and 48 km P90**. The improvement from carrying multiple trajectories was stronger at four and eight satellites. These figures describe point errors in a simulation conditional on receiving useful signals.

![Cumulative receiver error distributions by method and number of satellites](receiver-errors-by-branch.png)

| Estimator | 4 satellites, median / P90 km | 8 satellites | 16 satellites |
|---|---:|---:|---:|
| Strongest trajectory, Gaussian with central scatter | 127 / 611 | 77 / 278 | 56 / 161 |
| Strongest trajectory, Gaussian with empirical covariance | 139 / 494 | 88 / 220 | 53 / 141 |
| Strongest trajectory, Student | 93 / 368 | 43 / 103 | 25 / 49 |
| Every RF trajectory, Student mixture | 93 / 320 | 40 / 90 | 25 / 48 |

On the **other seven emitter and noise realizations**, we removed the added branch ambiguity and ran the same point estimators at 16 satellites with the conditional RF state perturbations still present. Across 1,792 site-realizations the central-scale Gaussian produced **49 / 144 km** median/P90, the empirical-covariance Gaussian **50 / 126 km**, and the Student **22 / 45 km**. The Student median ranged from 21.5 to 23.7 km across individual repeats. It beat the empirical Gaussian on 1,466 of 1,792 matched trials, with one tie. This checks transfer to new simulated emitter, orbit, and noise draws at the original 256 sites. It still relies on the same historical donor library and assumed probability of decoding a usable one-second signal. [Conditional-state results](independent-conditionals.json) · [Per-site comparisons](independent-conditionals.csv)

## Nominal state uncertainty and a finite receiver-clock prior

Across all eight draws per site, we also profiled a common receiver intercept with a zero-mean Gaussian prior of standard deviation 299.79 m/s. The shared drift prior stayed at 5 m/s². These priors match the ones used by the main posterior calculation. The Student and paired empirical-Gaussian point estimators share the same soft horizon and use the same conditional RF satellite states. The main Gaussian integrates clock and conditional spacecraft uncertainty and reports a posterior mean. Its 90th-percentile error was smaller than the Student mode at two satellites (699 versus 765 km). With a single satellite, the receiver can have nearly tied separated solutions even under a finite clock prior. The main analysis retains their probability mass.

| Distinct satellites | Student median / P90 km | Trials within 100 km | Matched Gaussian median / P90 km |
|---|---:|---:|---:|
| 2 | 192 / 765 | 575 / 2,048 (28.1%) | 210 / 813 |
| 4 | 68 / 234 | 1,354 / 2,048 (66.1%) | 111 / 369 |
| 8 | 35 / 88 | 1,898 / 2,048 (92.7%) | 70 / 198 |
| 16 | 22 / 46 | 2,042 / 2,048 (99.7%) | 50 / 121 |

The 99.7% is an empirical success fraction under the assumed data-generating process. The independent finite-prior grid check shifted the Student point by at most 4.69 km at two satellites and 1.53 km at four or more across the checked sites. [Every matched estimate](all-finite.csv) · [Per-site summaries](finite-sites.csv) · [Pooled success counts](finite-summary.json) · [Refinement check](finite-grid-check.csv)

![Error and within-100-km rates by observation count](finite-estimators.png)

![Median Student location error at each of the 256 sampled sites](finite-student-sites.png)

## How often a different trajectory matters

Observed inputs were the candidates from *ten* site-blind rooftop development recordings. Their random-frame folds each supplied one to six RF trajectories, a preferred trajectory, and weights proportional to exp(16 × training score). These empirical weights have no independent calibration as probabilities of the correct branch. Each synthetic observation used the development recording that supplied its conditional state-error draw, a uniformly random fold, and one hidden branch sampled by RF weight. The simulated top-branch mismatch rate is therefore an assumption translated into consequences for localization. [Rooftop candidate provenance](../../20261206-single-second-receiver/blind-state/RESULTS.md)

At the hidden branch, we kept the conditional position/velocity discrepancy already drawn for that observation. We attached alternative branches to that baseline by transporting their relative position and inertial velocity in the hidden branch’s radial, transverse and normal basis, then converting velocity back to the new frame rotating with Earth. Every alternative got its own rotating-frame orbital acceleration. Each estimator received either the preferred branch or the entire weighted bank. Hidden branch identity stayed in a separate audit file.

The preferred label equaled the simulated hidden label in 1,523 of 4,096 observations. Many labels represent nearly identical states. The preferred position differed from the hidden branch by over 1 km in **353** observations, and by over 100 km in **328 (8.0%)**. The 95th/99th percentiles of extra displacement were 131/262 km. Fifty-one velocity displacements exceeded 100 m/s. In 30 of 256 sixteen-observation sequences, at least one preferred trajectory put the spacecraft below the true receiver’s horizon. With only the conditional state uncertainty, three individual observations did so. [Branch audit and error quantiles](branch-summary.json)

## Alias estimator and global search

All methods jointly maximize over position on the WGS84 surface, free common rate offset in m/s, and drift with zero-mean normal prior of standard deviation 5 m/s². A constant drift adds to each one-second slope and accumulates in the rate at elapsed time t. The residual pair is ordered apparent range rate, apparent range acceleration. One Gaussian and the Student use exactly the fitted central scatter [[13,168.13, 216.44], [216.44, 24.269]]. The Student has 1.3983 degrees of freedom. The second Gaussian uses sample covariance [[368,865.56, 4,550.00], [4,550.00, 157.135]]. All locations and methods use the same 66 calibration and 66 held-out error donors, point satellite states and observed rate histories. Near the horizon, each likelihood gets a factor 0.001 + 0.999 × Φ(above-tangent height / 5,000 m). The floor permits a grossly displaced branch. The mixture sums branch likelihoods by RF weight at each visit before multiplying across visits. These choices omit the variation of small state errors in the per-position likelihood. [Clock-error calibration](../noise/NOISE.md)

The first search covers the entire Earth on a 4° grid. The visibility factors place upper bounds on the log likelihood and permit pruning only cells whose maxima already fall below a trial score. The five strongest spatially separated coarse modes are refined to 0.0125°. The clock parameters use iteratively reweighted least squares, including the branch responsibilities for mixtures. This is a numerical joint maximum. It produces a point estimate and does not quantify posterior area. We evaluate the result by great-circle distance to the hidden receiver. No receiver coordinate or truth-branch label enters the search. All eight Monte Carlo repeats reuse the same empirical RF library.

A second search for every 16th site halved the grid spacing and approximately doubled nuisance iterations. Across methods and observation counts the largest median shift was 0.96 km, and the maximum shift was 6.61 km. An independent analytic Gaussian solve recovered the native likelihood, additive rate offsets canceled with a free intercept, duplicate branches preserved the likelihood, and a correct top-branch draw reproduced every component of the conditional state exactly. [Convergence audit](checks.json) · [Per-site estimates](robust-plus.csv) · [Independent checks](check_robust.py)

## Reproduction

From the tracker repository, run these commands with its Python environment on the existing offline inputs.

```sh
ALIAS=reports/receiver-localization/20261206-multisat-receiver/alias
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
.venv/bin/python "$ALIAS/build_alias.py"
g++ -O3 -std=c++17 -shared -fPIC -o "$ALIAS/robust.so" "$ALIAS/robust.cpp"
.venv/bin/python "$ALIAS/check_robust.py"
.venv/bin/python "$ALIAS/run_robust.py" --name robust-plus
.venv/bin/python "$ALIAS/run_robust.py" --stride 16 --step 2 --coarse-steps 12 --local-steps 30 --name grid-convergence-plus
.venv/bin/python "$ALIAS/plot_check.py"
.venv/bin/python "$ALIAS/run_robust.py" --conditional-repeats 1 2 3 4 5 6 7 --n 16 --name independent-conditionals
.venv/bin/python "$ALIAS/run_robust.py" --conditional-repeats 0 1 2 3 4 5 6 7 --n 2 4 8 16 --methods top-gaussian-empirical top-student --bias-sd 299.792458 --name all-finite
.venv/bin/python "$ALIAS/run_robust.py" --conditional-repeats 0 --n 2 4 8 16 --methods top-gaussian-empirical top-student --bias-sd 299.792458 --stride 16 --step 2 --coarse-steps 12 --local-steps 30 --name all-finite-check
.venv/bin/python "$ALIAS/summarize_finite.py"
```
