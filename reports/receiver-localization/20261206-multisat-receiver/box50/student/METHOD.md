# Locating the receiver within a known 50 × 50 km square

The clock-marginalized Student fit reached a **13.0 km median error** after 16 distinct one-second satellite observations, with **23.8 km at the 90th percentile**. The box center alone gave a 20.0 km median error and 27.3 km at the 90th percentile. Sixteen observations improved the point estimate in 73.1% of the 2,048 paired trials.

| Satellites | Median error | 90th-percentile error | Within 5 km | Within 10 km | Closer than center | Median nominal 90% area | Empirical coverage |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 19.67 km | 27.33 km | 2.9% | 11.8% | 52.1% | 2,211 km² | 90.8% |
| 2 | 19.07 km | 27.18 km | 3.3% | 13.3% | 56.2% | 2,128 km² | 90.7% |
| 4 | 17.88 km | 26.93 km | 3.9% | 17.0% | 60.7% | 1,946 km² | 90.2% |
| 8 | 15.90 km | 25.95 km | 5.1% | 22.5% | 65.9% | 1,613 km² | 88.1% |
| 16 | 12.99 km | 23.77 km | 9.5% | 33.7% | 73.1% | 1,136 km² | 87.0% |

We reused the 2,048 historical emitter sequences and identical simulated measurements from the worldwide study. Each clip provides an estimated Earth-fixed spacecraft position, velocity, acceleration, and a measured receiver–satellite range rate and its time derivative. The likelihood conditions on the estimated spacecraft state, matching the worldwide Student point-estimate arm. The synthetic observations retain the Fullsamp07-based state errors. A fixed 5 km uncertainty in the horizon and a 0.1% visibility floor soften the geometry near the edge of the sky. [Inputs and original heavy-tailed fit](../../alias/RESULTS.md)

At candidate ground coordinate \(x\), write \(\rho_i=\|p_i-x\|,\ u_i=(p_i-x)/\rho_i\) and

$$
g_i=u_i^\mathsf{T}v_i,\qquad h_i=u_i^\mathsf{T}a_i+\frac{\|v_i\|^2-g_i^2}{\rho_i}.
$$

The offset \(b\) in observed range rate and the steady drift \(d\) have independent zero-mean normal priors with standard deviations 299.792458 m/s and 5 m/s². One draw of each applies to the whole sequence. For measured pair \(y_i\) and elapsed time \(t_i\), the residual at a clock setting is

$$
z_i=y_i-(g_i+b+d\,t_i,\ h_i+d).
$$

To estimate position, integrate the joint likelihood over both unknown clock quantities,

$$
L(x)\ \propto\ \prod_i P_i(\mathrm{visible}\mid x)
\int\!\!\int \phi_b(b)\phi_d(d)
\prod_i\left[1+\frac{z_i^\mathsf{T}S^{-1}z_i}{\nu}\right]^{-(\nu+2)/2}\,db\,dd.
$$

The calibrated degrees of freedom are 1.3983 and the bivariate scatter matrix has diagonal square roots 114.75 m/s and 4.93 m/s². We marginalize the common clock for every candidate location and prefix. The prior is uniform in the local east/north box coordinates. We report posterior means in those coordinates and WGS84 geodesic errors to the hidden receiver. A square centered on the true receiver would give that receiver away. Its placement here keeps the true offset uniform throughout the square separately for each sequence.

**Why does one observation add so little?** Across 32,768 clips, the median spread in predicted range rate across the *entire box* was 186 m/s, compared with the unknown common receiver offset's 300 m/s standard deviation. The median spread in acceleration across the box was 0.98 m/s², about one fifth of the measured Student core scale for that quantity. The median one-satellite point moved 1.15 km from the box center. The median sixteen-satellite point moved 13.4 km. Multiple independent emitter directions help discriminate locations while fitting the same common offset and drift. [Full-box observable spans](contrast.json)

**How well calibrated is the confidence area?** We reused the previous experiment's site hash split and kept all eight sequences per site together. The 1,024 calibration sequences determined one retained-mass threshold per prefix. The table scores the separate 128 sites. Site-bootstrap intervals condition on the calibrated thresholds, historical inputs and finite rooftop error library.

| Satellites | Calibrated probability mass | Held nominal coverage | Held calibrated coverage | 95% held-site bootstrap interval | Held median calibrated area |
|---:|---:|---:|---:|---:|---:|
| 1 | 88.17% | 90.2% | 89.0% | 86.9–90.9% | 2,161 km² |
| 2 | 89.57% | 90.8% | 90.0% | 88.0–91.9% | 2,113 km² |
| 4 | 89.83% | 90.2% | 90.2% | 88.5–92.0% | 1,936 km² |
| 8 | 91.55% | 88.0% | 90.5% | 88.8–92.2% | 1,681 km² |
| 16 | 92.25% | 85.6% | 88.0% | 85.8–89.9% | 1,228 km² |

**Numerical checks.** The clock integral uses a uniform trapezoid grid with 151 × 97 points out to six prior standard deviations in each dimension. A fast power-law interpolation evaluates the heavy-tailed density. Geographic evaluation uses 13 × 13 nodes spanning the box and bicubic interpolation of the smooth clock-marginal log likelihood. We evaluate visibility directly at each of 10,000 cell centers of width 0.5 km, normalize the posterior and sum the highest-density cells to obtain each credible area. The true receiver score is evaluated directly after building the entire surface. For 320 fixed test prefixes, widening and refining the clock integration, computing 21 × 21 spatial nodes, and using 0.25 km cells moved the posterior mean by a maximum of 4.52 m, changed every region area by less than 0.01%, and reproduced all truth-in-region classifications. Direct evaluation on an independent 701 × 321 physical-clock grid with exact powers agreed within \(1.41\times10^{-5}\) log units over 80 likelihoods. [Numerical validation](validation.json) · [All estimates](estimates.csv) · [Held-site calibration](calibration.json)

To reproduce, compile [integrate.cpp](integrate.cpp) using a C++17 compiler with optimization, shared-library and position-independent flags, with output alongside the source as integrate.so. Run [study.py](study.py) with the tracker Python environment and one BLAS thread. The full study used five workers and 23 s on the study host. For the numerical reference use 21 spatial nodes, 200 cells per spatial dimension, 301 bias samples, 193 drift samples, 7.5 prior standard deviations on either side, a site stride of 32 and the output name refined. Run [check.py](check.py), [calibration.py](calibration.py) and [contrast.py](contrast.py) for the audits.
