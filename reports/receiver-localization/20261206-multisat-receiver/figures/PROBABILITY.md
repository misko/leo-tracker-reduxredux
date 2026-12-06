# Can geography predict the chance of locating a receiver within 100 km?

The global success rate increased from **1.3% for one satellite to 84.8% for 16**. A geographic smoother gave slightly higher prediction error than the global rate at each observation count when evaluated at a previously unseen site. All three tested smoothing distances gave this result.

| Satellites | Trials within 100 km / 2,048 | Global success rate | Global Brier loss | Spatial Brier loss | Difference and 95% site-bootstrap interval |
|---:|---:|---:|---:|---:|---:|
| 1 | 27 | 1.3% | 0.01302 | 0.01311 | +0.00009 (+0.00002 to +0.00015) |
| 2 | 386 | 18.8% | 0.15310 | 0.15410 | +0.00101 (+0.00016 to +0.00185) |
| 4 | 871 | 42.5% | 0.24466 | 0.24538 | +0.00071 (−0.00080 to +0.00229) |
| 8 | 1,341 | 65.5% | 0.22627 | 0.22895 | +0.00268 (+0.00146 to +0.00397) |
| 16 | 1,737 | 84.8% | 0.12894 | 0.12963 | +0.00068 (−0.00033 to +0.00172) |

The main smoother uses a 1,500 km Gaussian distance scale. Each held-out prediction excluded all eight trials from that receiver site, including when calculating the global baseline. Brier loss is the average squared difference between the predicted probability and the observed success or failure. Lower is better. The paired intervals condition on these satellite epochs and RF error samples. [Prespecified protocol](PROBABILITY-PROTOCOL.md) · [750, 1,500 and 3,000 km comparisons](probability-validation.csv)

![Observed and spatially smoothed success rates for five observation counts](world-probability-100km.png)

At 16 observations, the middle 80% of Earth area received map predictions of **81.2–88.4%**, while the typical mapped cell's 95% interval spanned **9.3 percentage points**. A typical cell drew on the equivalent of 14 local sites before shrinkage. The 256 observed sites show genuine variation in their eight trials, yet using the locations of their neighbors did not improve prediction at an unseen site. Under the observation and noise assumptions in this simulation, the **global rate for the relevant number of satellites** is the better supported estimate.

![Held-out Brier loss differences and uncertainty width for the mapped probabilities](world-probability-validation.png)

[Eight-trial site counts and out-of-site predictions](probability-sites.csv) · [Global 5° grid with uncertainty and effective local sample size](world-probability-grid.csv.gz) · [Numeric summary](probability-summary.json)
