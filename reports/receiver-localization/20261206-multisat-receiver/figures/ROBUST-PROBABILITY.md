# Geographic validation for the robust Student-t point estimate

The robust estimator landed within 100 km in 2,042 of 2,048 16-satellite sequences and within 50 km in 1,906. The geographic map showed little predictive value at unseen sites. At 100 km the prespecified 1,500 km smoother had higher held-out Brier loss than the pooled baseline for every observation count.

| Satellites | Within 100 km | Within 50 km | Geographic minus pooled loss at 100 km | Geographic minus pooled loss at 50 km |
|---:|---:|---:|---:|---:|
| 2 | 28.1% | 11.7% | +0.00207 | +0.00096 |
| 4 | 66.1% | 36.7% | +0.00235 | +0.00132 |
| 8 | 92.7% | 68.0% | +0.00022 | −0.00037 |
| 16 | 99.7% | 93.1% | +0.00001 | +0.00083 |

The 50 km threshold and eight observations gave the only decrease in mean loss for the primary smoother. Its site-bootstrap 95% interval was −0.00187 to +0.00116. Across both thresholds, all observation counts and the 750, 1,500 and 3,000 km sensitivity scales, none of the three favorable mean differences had an interval excluding zero. The evaluation withheld all eight observations from a site, tested the fit at the other 255, and repeated this for all 256 sites. The 16-satellite, 100 km result had only six failures in the full simulation, leaving little evidence about their geographic distribution.

![Robust receiver success probabilities at 100 km and 50 km](robust-world-probability.png)

[Validation at all three distance scales](robust-probability-validation.csv) · [5° map of probability and site-bootstrap bounds](robust-world-probability-grid.csv.gz) · [Original geographic protocol](PROBABILITY-PROTOCOL.md)
