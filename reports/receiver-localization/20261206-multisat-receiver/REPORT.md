# Locating a stationary receiver from successive one-second Starlink observations

At the same 256 Earth locations used in the single-satellite study, the median receiver error fell from **1,036 km with one satellite to 47 km with sixteen** in the global probability-map analysis. An outlier-resistant fit to the same RF observations reached **22 km median and 46 km at the 90th percentile** with sixteen satellites. In the probability-map analysis, sixteen satellites improved on one in **99.2% of sequences**, and the eight-trial median improved at **all 256 sites**. This experiment estimates what a receiver could learn **given a usable observation from each distinct emitter**. The time to acquire that many signals on a rooftop remains a separate measurement.

## Accuracy by number of observations

Each row uses the same 2,048 sequences, with eight different historical starts per location. Adding observations extends the existing sequence. Distances refer to the point estimate from the full Earth-surface probability map. The 90th percentile gives the distance within which 90% of the point estimates landed.

| Distinct satellites | Median elapsed time between first and last clip midpoint | Median error | 90th-percentile error | Within 50 km | Within 100 km | Truth inside nominal 90% region |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0 s | 1,036 km | 1,928 km | 0.5% | 1.3% | 88.3% |
| 2 | 3 s | 244 km | 699 km | 6.3% | 18.8% | 83.6% |
| 4 | 9 s | 118 km | 330 km | 17.3% | 42.5% | 82.3% |
| 8 | 21 s | 70 km | 186 km | 34.2% | 65.5% | 81.4% |
| 16 | 45 s | 47 km | 116 km | 52.6% | 84.8% | 79.6% |

![Actual receiver-error distributions, probability-region sizes and observed coverage](figures/position-errors.png)

Adding the second satellite improved the point estimate in 89.2% of sequences. Going from two to four improved 77.1%, four to eight improved 74.7%, and eight to sixteen improved 71.6%. A new measurement can move a lucky estimate farther from the true receiver even as the set of plausible locations shrinks. The first sequence illustrates this directly. [All sequence estimates](inference/prefixes.csv) · [Statistics at each of the 256 sites](inference/sites.csv)

## What changes when the fit allows for RF outliers?

The rooftop range-rate and acceleration errors have a narrow core and occasional large deviations. A heavy-tailed Student likelihood lets a clip that disagrees strongly with the others exert less influence. We fitted location, receiver clock offset and drift jointly for each nested sequence. For a matched control we also fitted a Gaussian joint mode using the empirical covariance and identical geometry, clock priors and search. A single emitter frequently leaves two distant solutions, so the single-emitter result uses the full surface probability map.

| Satellites | Matched Gaussian point fit, median / 90th percentile | Student point fit, median / 90th percentile | Student within 100 km |
|---:|---:|---:|---:|
| 2 | 210 / 813 km | 192 / 765 km | 28.1% |
| 4 | 111 / 369 km | 68 / 234 km | 66.1% |
| 8 | 70 / 198 km | 35 / 88 km | 92.7% |
| 16 | 50 / 121 km | 22 / 46 km | 99.7% |

With two emitters, the full Gaussian probability map gave a better 90th-percentile distance than choosing the best Student peak (699 versus 765 km). At eight and sixteen emitters the Student fit improved the median and the upper tail substantially. At sixteen it placed **2,042 of 2,048** sequences within 100 km. Its point errors can be tested against simulated truth. The calibrated regions described below belong to the full probability-map estimator. [Paired distributions](alias/finite-estimators.png) · [Robust results at each location](alias/finite-sites.csv) · [Individual estimates](alias/all-finite.csv)

![Median location error at each site with the outlier-resistant fit](alias/finite-student-sites.png)

## What the receiver actually observed

**The historical sky.** The sites are distributed uniformly by WGS84 surface area, including oceans, with height set to zero. Sixteen start epochs span December 4–5, 2026 UTC. Each site receives eight distinct epochs. At each of the sixteen clip midpoints the simulator propagates the latest eligible archived elements with SGP4 and selects one as-yet-unused satellite uniformly above that site's geometric horizon. The elements had a median age of 16.4 hours. Successive midpoints are 1–5 s apart. Sixteen one-second clips spanned 24–61 s between their first and last midpoints. [Historical inputs and reproducible sky query](sky/README.md) · [SGP4 reference](https://celestrak.org/publications/AIAA/2006-6753/)

The 32,768 observations selected 10,577 different NORAD IDs. Between 157 and 609 eligible spacecraft were above the local horizon at an observation, with a median of 380. For example, at 10.8353° S, 169.5516° E on December 4 at 00:00 UTC, the archived sky contained 281 named satellites. The random sequence started with STARLINK-35397 at 3.43° elevation, then STARLINK-32176 five seconds later at 13.47°. The highest satellite at the first midpoint was STARLINK-32857 at 71.71°. The median selected elevation across the study was just 7.36°. Terrain, antenna pattern, beam scheduling, channel occupancy and decoder success can change the effective sky substantially. [All 281 satellites at the example location](sky/case0-first-sky.csv) · [All selected emitters for the first repeat](sky/emissions.csv)

**The RF estimate for each emitter.** The simulation perturbs the TLE satellite position and velocity by a complete six-component residual from a site-blind FULLSAMP07 estimate, rotated into the new orbit. The median 3D perturbations were **5.14 km and 5.48 m/s**. The 90th percentiles were **12.63 km and 14.13 m/s**. Ten rooftop development clocks supplied these paired state residuals. For the measured range rate and its derivative, a separate collection supplied coupled errors from 132 spacecraft, with 66 reserved for calibration and 66 for draws. All repeats reuse these finite libraries. [State and observation provenance](sky/METHODS.md) · [Noise model](noise/NOISE.md)

**What goes into the location fit.** For each clip the solver receives a noisy Earth-fixed satellite state, an RF-derived apparent range rate and range acceleration, and elapsed time. It searches the whole WGS84 surface with a prior uniform in area. True receiver coordinates enter only after fitting. The primary analysis assumes the observation is associated with the correct emitter and its conditional orbit solution. TLEs generate and score the simulated geometry. The locator receives the perturbed state. The simulation assumes a stationary receiver with a known surface-height constraint. It estimates horizontal position.

For a candidate receiver at \(r\), let \(u=(p-r)/\rho\), where \(\rho=\lVert p-r\rVert\) and \(p,v,a\) are satellite position, velocity and acceleration in Earth-fixed coordinates. A single observation predicts

$$
g=u^\mathsf{T}v,\qquad h=u^\mathsf{T}a+\frac{v^\mathsf{T}v-g^2}{\rho}.
$$

A positive \(g\) means the satellite and receiver are separating. The observed pair has mean \((g+b+dt,\ h+d)\). All satellites in a sequence share one unknown receiver offset \(b\) and drift \(d\), with assumed standard deviations 299.79 m/s and 5 m/s². The global solver integrates over both. It propagates the six-dimensional satellite-state covariance into the predicted pair, models uncertainty near the horizon, and weights each surface cell by area. Its point estimate is the normalized mean surface normal, converted to latitude and longitude. Distances use the mean Earth radius and the central angle between geodetic normals. A one-satellite point estimate can fall between two distant plausible regions.

![The actual first site, with the same nested sequence at all five observation counts](figures/one-receiver.png)

## Where on Earth is this easier?

The dots give **actual simulated error at each site**. Each dot is the median over eight independently resampled skies and error histories. At sixteen satellites, the middle 80% of site medians ran from **31 to 73 km**. In each panel the point marks where the simulated receiver actually stood.

![Error at all 256 sites for each observation count](figures/world-observed-errors.png)

A direct answer for an untested location is the estimated probability of coming within a specified distance. We used **100 km** and spatially averaged the trials on a 5° globe. For validation we removed all eight observations from the site being predicted. The pooled worldwide rate had lower mean prediction error than each of three geographic smoothers, at every observation count. The maps show the study's measurements and their spatial averages. For a new site, **84.8% within 100 km at sixteen satellites** is better supported for this probability-map estimator than a city-specific adjustment. [Geographic prediction validation](figures/world-probability-validation.png) · [Raw site probabilities](figures/probability-sites.csv)

![Estimated probability of locating the receiver within 100 km; dots give the raw eight-trial results](figures/world-probability-100km.png)

## Geographic success with the outlier-resistant fit

At sixteen satellites the Student fit landed within **50 km in 1,906 of 2,048 sequences (93.1%)**. The corresponding rates at two, four and eight emitters were 11.7%, 36.7% and 68.0%. The map shows both the 50 km and 100 km targets. With six failures at the 100 km target across the entire sixteen-satellite experiment, regional failure rates are particularly difficult to estimate.

![Robust point-estimate probabilities at 100 and 50 km, for two, four, eight and sixteen observations](figures/robust-world-probability.png)

With all eight sequences from each test site withheld, the predefined 1,500 km spatial smoother had higher average Brier loss than the pooled rate at every observation count for the 100 km target. At 50 km the small apparent gain at eight satellites fell within bootstrap uncertainty. For a new location with an unknown sky, use the worldwide rate for the chosen estimator and number of observations. Once the actual satellite states and timing are known, compute a location probability map for that particular sequence. [Robust geographic validation](figures/robust-probability-validation.csv)

## A map that can be calculated from a catalog

A cheaper map uses only the predicted sky at each grid point, plus an RF error model. Project the derivatives of \(g,h\) onto ground east and north, add the two clock derivatives, and sum the information contributed by each emitter. Eliminate the common clock variables from the information matrix to obtain the local two-dimensional position information \(I\). The equivalent radius of the local 90% ellipse is

$$
r_{90}=\sqrt{\chi^2_{2,0.9}}\,(\det I)^{-1/4}.
$$

We computed this at 2,592 grid centers, over 16 archived skies and 48 draws per sky, giving **1,990,656** nested sequences. For sixteen satellites, 80% of Earth's area had a typical predicted local radius between **94 and 104 km**. The larger local ellipses indicate less favorable geometry. Against the actual median errors from the eight sequences at each of 256 sites, the sixteen-satellite rank correlation was effectively zero. Changing the number of usable emitters had a much larger and better-established effect.

![Relative local uncertainty from archived sky geometry on a five-degree grid](figures/world-geometry.png)

The dense map freezes satellite geometry at the initial epoch while retaining the clock's elapsed times. We checked it against all 2,048 evolving sequences. At sixteen satellites the median local radius was 98.8 km in the evolving geometry and 99.0 km on the dense grid. The middle 80% of individual frozen-to-evolving radius ratios were 0.886–1.134. The full error measurements above propagate the actual sky at every clip. Local ellipse size, global credible-region size and distance from the estimated position to truth measure different quantities. [Analytic gradients, grid and validation](figures/GEOMETRY.md)

## Confidence, clock assumptions and uncertain satellite states

**Geographic confidence needs calibration.** At sixteen satellites the nominal 90% region contained truth in 79.6% of all trials. We selected half the sites by hash to calibrate the probability threshold and scored it on the other half. Increasing the retained model probability to **97.62%** gave **90.0%** coverage on 1,024 held-site sequences, with a 95% site-bootstrap interval of **88.2–91.9%**. The median area on those sites grew from **18,202 to 28,265 km²**. This changes the extent reported around the estimate. The point error is unchanged. The holdout shares the rooftop error library with the calibration sites. [All five coverage checks](inference/CALIBRATION.md)

**Knowing which emitters are visible already supplies information.** On the matched first repeat, median errors in km were as follows. A broad clock uses prior standard deviations of 10,000 m/s and 100 m/s². The known-clock case removes the true simulated oscillator error.

| Inputs and clock uncertainty | 1 satellite | 2 satellites | 4 satellites | 8 satellites | 16 satellites |
|---|---:|---:|---:|---:|---:|
| Visibility of observed satellites only | 1,628 | 1,074 | 655 | 389 | 187 |
| RF timing, broad clock | 1,476 | 524 | 143 | 77 | 49 |
| RF timing, shared clock | 994 | 270 | 131 | 75 | 45 |
| RF timing, known clock | 1,008 | 238 | 115 | 71 | 45 |

The shared clock matters particularly at one or two emitters. The data archive has no distinct-spacecraft, separate-recording observations at 1–5 second separations with which to measure the drift prior directly. The primary fit uses the fact that each observed satellite should be above the horizon. A separate test gave the solver an approximate map of how many satellites could have been chosen at each candidate location under the simulated uniform selection rule. This additional catalog information moved the first-repeat median from 994 to 947 km at one satellite and from 45.3 to 45.6 km at sixteen. The approximate eligible counts matched simulated truth within 1.92% at the 90th percentile. [Clock and visibility controls](inference/statistics.json) · [Catalog-selection sensitivity](inference/selection.json)

**Uncertain orbital solutions.** Some rooftop clips admit several candidate satellite trajectories. In a separate stress test, the simulator drew a hidden candidate from the observed RF weights and gave the solver either the preferred trajectory or the full set. Those weights are an assumption about ambiguity. In this scenario, 8.0% of preferred states differed from the selected underlying trajectory by more than 100 km. At sixteen satellites a Gaussian point fit gave 53 km median error and 141 km at the 90th percentile. An outlier-resistant Student fit to the same preferred states gave 25 and 49 km. Carrying every candidate gave 25 and 48 km. At four satellites, retaining alternative trajectories reduced the Student fit's 90th-percentile error from 368 to 320 km. These fits profile the clock and report point estimates. [Matched trajectory-ambiguity study](alias/RESULTS.md)

## Numerical checks and reproducibility

All 32,768 emitters passed an independent comparison with their saved visibility rosters. Each sequence contained sixteen distinct IDs and each site used eight distinct start epochs. A direct joint-matrix solve and finite-difference derivatives agreed with the global solver's integrated log likelihood to within \(1.6\times10^{-7}\). Halving the surface-grid spacing from 0.25° to 0.125° on 32 sites and five prefixes changed the inferred point by a median **0.07 km**, 90th percentile **0.63 km**, maximum **2.46 km**. Nominal-region coverage agreed in 159 of 160 comparisons. [Sky verification](sky/verification.json) · [Independent score audit](sky/score-audit.log) · [Grid check and full summary](inference/statistics.json)

The calculation uses archived observations throughout. Each new geographic target is simulated. Transferring the residuals measured at one rooftop to different receivers, antennas and skies is the main empirical limitation. Shared transmitter errors, oscillator drift across different emitters, successful emitter association, and the rate of obtaining usable one-second clips are particularly important for a hardware trial. The reported elapsed times assume the receiver can make the specified observations. The experiment fits no learned frequency-dependent calibration coefficient.

The sky generator and saved rosters accept arbitrary archived dates and WGS84 positions covered by the catalog. The inversion can be rebuilt from [the scoring source](inference/score.cpp) and [the surface search](inference/run.py). Compile with a C++17 compiler using the shared-library and position-independent flags and name the library score.so alongside run.py. Run the search once per repeat with the project Python environment, then [summarize](inference/summarize.py), [calibrate](inference/calibrate.py) and [render the distributions](figures/plot_results.py). [Paired noise draws and generation](noise/NOISE.md) · [All site-level statistics](figures/by-site.csv)
