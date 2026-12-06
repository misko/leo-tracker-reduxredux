# How much does Starlink RF refine a 50 × 50 km receiver search box?

**The box center alone had 20.0 km median error. With sixteen distinct one-second RF observations, the outlier-resistant estimate had 13.0 km median error.** The chance of landing within 10 km rose from **11.8% to 33.7%**. A single satellite added little to this starting knowledge.

## Accuracy by number of observations

The same 2,048 sequences at the original 256 sites were used at every observation count. For each sequence, we placed the known box so that the hidden receiver lay at a uniformly random offset within it. The box stayed fixed as observations accumulated. The point estimate averages the locations inside the box by their probability under a heavy-tailed Student model for the rooftop measurement errors.

| Distinct satellites | Median error | 90th-percentile error | Within 5 km | Within 10 km | Closer than the box center | Median nominal 90% region |
|---:|---:|---:|---:|---:|---:|---:|
| 0, box center | 20.0 km | 27.3 km | 2.9% | 11.8% | — | 2,250 km² |
| 1 | 19.7 km | 27.3 km | 2.9% | 11.8% | 52.1% | 2,211 km² |
| 2 | 19.1 km | 27.2 km | 3.3% | 13.3% | 56.3% | 2,128 km² |
| 4 | 17.9 km | 26.9 km | 3.9% | 17.0% | 60.7% | 1,946 km² |
| 8 | 15.9 km | 26.0 km | 5.1% | 22.5% | 65.9% | 1,613 km² |
| 16 | 13.0 km | 23.8 km | 9.5% | 33.7% | 73.1% | 1,136 km² |

![Receiver error, chance of landing within ten kilometers and paired comparisons with using the box center](figures/box-localization.png)

With sixteen satellites, the **mean paired reduction** in distance error was **5.37 km**, with a 95% site-bootstrap interval of **4.96–5.76 km**. The difference between the two medians was 7.05 km. Across the whole experiment, 27% of sequences ended farther from the receiver than the box center. [All Student estimates](student/estimates.csv) · [Gaussian comparison](gaussian.csv) · [Paired statistics](figures/results.json)

## How the box changes the location estimate

A uniform 50 × 50 km square gives each position coordinate a standard deviation of 14.43 km before receiving any signal. Even the corners are only 35.36 km from the center. In the one-satellite global search, distant candidate locations drove the error to a median of 1,036 km. The bounded search discards those locations immediately. The remaining task is to distinguish positions tens of kilometers apart whose predicted range rates and accelerations can be very similar.

Across 32,768 simulated clips, the median span in predicted **range acceleration across the entire box** was only **0.98 m/s²**, compared with a rooftop Student error scale of **4.93 m/s²**. The median range-rate span was **186 m/s**, but the receiver clock started with a **300 m/s** uncertainty in the common rate offset. Satellites seen from several directions help separate that shared offset from the change caused by receiver position. [Within-box signal contrasts](student/contrast.json)

The **same Student joint peak estimator** used in the global experiment had a sixteen-satellite median error of **22.4 km globally** and **16.3 km inside the box**. Integrating over the receiver clock and averaging the remaining locations inside the box reduced that to **13.0 km**. The earlier Gaussian probability-map estimator also benefited from the tighter prior. Its sixteen-satellite median fell from **47.1 to 17.4 km**. The two baselines isolate the gain from the known box and the further gain from the point-estimation method. [Global study](../REPORT.md) · [Matched bounded peak study](robust/RESULTS.md)

With just one observation, the best-fitting Student point landed on the perimeter in **98.7%** of sequences. Its density was typically only **1.18 times** the density at the center. Selecting that peak gave **36.8 km** median error. Averaging over plausible positions moved the estimate a median of just **1.15 km** from the center. This distinction matters whenever most of the box remains plausible.

![Probability over the same 50 km box for one, two, four, eight and sixteen observations, with the truth and the posterior mean marked](figures/one-box.png)

This is the first sequence in the original simulation. Its receiver happened to be 6.88 km from the box center. At sixteen satellites, the estimate was 11.5 km from truth. Across all 241 sequences with truth initially within 10 km of the center, the RF estimate beat the center in 24% of trials. For the 1,027 sequences with truth more than 20 km from the center, it beat the center in 88%. Those groups explain the observed behavior. During inference the receiver does not know its true offset. [Breakdown by offset and by inferred area](figures/conditional.json)

## How much of the box remains plausible?

Without a signal, any region of 2,250 km² inside the 2,500 km² uniform box contains 90% of the prior probability. At sixteen satellites the median nominal 90% region shrank to **1,136 km²**, roughly half the starting 90% area. It contained the truth in **87.0%** of the simulated sequences. The area depends on the observations. In the quarter of sixteen-satellite sequences with the smallest fitted regions, the median error was **9.95 km**. In the quarter with the largest fitted regions, it was **16.24 km**.

![Typical nominal probability-region area and measured truth coverage at each observation count](figures/box-uncertainty.png)

A separate calibration used 128 sites and tested the fixed cutoff on the other 128, keeping all eight sequences from a site together. At sixteen satellites a **92.25% retained probability** covered **88.0%** of held-site truths. The median area on the held sites grew to **1,228 km²**. The 95% site-bootstrap interval was 85.8–89.9%. An independently demonstrated 90% field-coverage guarantee remains open. [Held-site calibration](student/calibration.json)

The boxes extend ±25 km east and north in a local azimuthal equidistant coordinate system on WGS84. The simulator draws offsets independently of the sky and noise, then solves for the box center reproducing each hidden location. The estimator receives only the box boundaries, perturbed satellite states, elapsed times and noisy range-rate/acceleration pairs. Truth is used for scoring. Both point errors and the baseline are evaluated at the surface. [Box generation and reproducible seed](boxgeo.py) · [Ellipsoidal geodesic calculations](https://proj.org/en/stable/geodesic.html)

The Student model integrates over a single clock bias and drift shared across all emitters. It uses the same finite priors, paired heavy-tailed rooftop error calibration, perturbed conditional satellite states and soft horizon as the previous Student point fit. It treats the supplied satellite states as fixed when scoring a possible receiver position. The Gaussian comparator propagates their conditional covariance. Doubling the Student calculation's spatial and clock resolutions on 320 preassigned prefixes shifted its estimates by at most **4.6 metres**. The experiment assumes a reliable starting box, a stationary receiver and a usable, correctly associated signal for every simulated observation. All RF noise calibration still comes from one rooftop. [Numerical checks](student/validation.json) · [Original satellite and noise inputs](../sky/METHODS.md)

For an independent field benchmark at the same rooftop, the ALGO08v3 comparison scores all 455 DS30 attempts, reprocesses six real one-second clips with its supplied prior, and repeats two frozen ALGO08v3 runs at both prior widths. [Results against ALGO08v3](../../comparison/README.md)
