# From rooftop clock residuals to simulated observations

The single-second frame-timing analysis supplies two observables at the same epoch. The first is apparent range rate in m/s, positive for recession. The second is its time derivative in m/s². Each earlier error pair was computed with a surveyed rooftop and a position-associated causal TLE. The simulated receiver never sees the rooftop coordinates or its own coordinates. Both observables come from one quadratic fit, so their errors travel together.

The original archive contains 160 clocks from 132 distinct spacecraft. Spacecraft were hash-split and one actual observed pair per spacecraft was hash-selected before this experiment. The 66 calibration spacecraft fit the likelihood. The other 66 supply the simulated errors. We removed the fitted calibration location (−215.95 m/s, −2.61 m/s²) from the measured pairs before introducing a new, unknown receiver clock. A calibrated receiver corresponds to retaining this historical correction and knowing the *new* receiver clock. Raw archive levels would also include the historical offset. [Original source ledger](../../20261206-single-second-receiver/global256/noise.csv) · [Representatives and split](../../20261206-single-second-receiver/global256/noise-per-spacecraft.csv)

## Observation model

For site $j$ and visit $i$, let $t_i$ be elapsed time in seconds since the first acquisition, $g_i$ the geometric range rate and $h_i$ the geometric range acceleration. Draw one historical residual pair $(e_i,f_i)$ for each distinct emitter. One receiver intercept and one receiver drift apply throughout the sequence.

$$
y_i = \begin{pmatrix}g_i\\h_i\end{pmatrix}
      + \begin{pmatrix}b_j+d_j t_i\\d_j\end{pmatrix}
      + \begin{pmatrix}e_i\\f_i\end{pmatrix}.
$$

The scenario draws $b_j$ with standard deviation 299.79 m/s (one part per million of the speed of light) and $d_j$ independently with standard deviation 5 m/s². The drift changes the measured rate across visits and the slope within each one-second visit. The same draws can be reused for zero-drift and externally calibrated clock tests.

Repeated observations in the existing archive give a scale for this sensitivity test. Among 27 same-spacecraft pairs separated by up to a minute, the median absolute rate difference was 21.4 m/s at a median 8.05 s separation. The median/P90 of absolute change divided by elapsed time were 2.52/11.75 m/s². Six pairs of distinct spacecraft seen simultaneously differed by a median 217.5 m/s in rate and 10.4 m/s² in acceleration. The archive has six further distinct-spacecraft pairs separated by 5.66–9.91 s. It contains no different-spacecraft, different-recording pairs at the requested 1–5 s gaps. These measured differences mix receiver, transmitter, fit, identification and ephemeris errors. They do not determine the true receiver drift distribution. [All 39 pairs](nearby-pairs.csv)

## Likelihood for inference

For a candidate surface location $r$, compute the residual pair $u_i = y_i-(g_i(r)+b+d t_i,h_i(r)+d)$. The calibration fit gives 1.3983 degrees of freedom and the two-dimensional Student scatter matrix

$$
S=\begin{pmatrix}13168.13 & 216.44\\216.44 &24.269\end{pmatrix}.
$$

Conditioned on $(b,d)$, the log likelihood up to an additive constant is

$$
-\tfrac{\nu+2}{2}\sum_i \log\left(1+u_i^\mathsf{T} S^{-1}u_i/\nu\right).
$$

The diagonal square roots are 114.8 m/s and 4.93 m/s². The corresponding scatter correlation is +0.383. The fitted distribution has infinite variance. Replacing the scatter matrix by the empirical sample covariance changes the likelihood substantially. The finite donor archive retains its measured outliers. Calibration ellipses with nominal 50%, 90% and 95% probability cover 30, 56 and 61 of 66 held-out measurements (45%, 85% and 92%). Geographic coverage needs a separate check after inversion.

With an unknown clock, integrate this likelihood over a common intercept and drift. A flat intercept prior assigns equal weight to every offset. At $N=1$ it removes absolute rate information exactly, leaving the marginal slope likelihood. At larger $N$, inter-visit rate differences carry information because the receiver intercept is shared. A known drift or measured oscillator prior can sharpen the inference. With flat priors on both intercept and drift, one visit can absorb both scalar measurements at every visible location. These identifiability statements also apply to global maps with multiple matching locations.

## Reproducing the draws

Run `OPENBLAS_NUM_THREADS=1 .venv/bin/python /srv/bulk/leo/research/20261206-multisat-receiver/noise/make_noise.py` from the tracker repository. Replicate zero uses `noise.npz` and replicates 1–7 use `noise-1.npz` through `noise-7.npz`. Within a site-replicate sequence the 16 visits have different donors. Across the 256 sites each held-out donor supplies three or four draws at each visit index. Each observation-count experiment takes a prefix of the same sequence. Replicate zero retains the original 256 donor assignments for its first observation.

| Array | Units and shape |
|---|---|
| `eps` | (256, 16, 2), centered paired empirical errors in m/s and m/s² |
| `donor_norad` | (256, 16), provenance of each draw |
| `shared_bias_mps`, `shared_drift_mps2` | (256,) each, one draw per site and replicate |
| `calibration_centered_errors`, `calibration_norad` | (66, 2) and (66,), disjoint from donor spacecraft |
| `t_scale`, `t_location`, `t_df` | Scatter (2, 2), calibration center (2,), scalar degrees of freedom |

The transfer to different sky geometries assumes that usable one-second bursts have the same residual distribution there as at the historic rooftop. Separate simulated spacecraft-state errors can overlap the ephemeris component of the observed residuals. Independent donor draws across emitters with a single added clock are a sensitivity model for that uncertainty. Eight draws per site improve Monte Carlo precision while reusing an empirical library of 66 held spacecraft. [Generator](make_noise.py) · [Fit and coverage audit](summary.json)
