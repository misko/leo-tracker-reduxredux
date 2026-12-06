# Site-held calibration of receiver regions

The 256 sites were split by a deterministic SHA-256 ordering of case IDs before any truth ranks were calculated. All eight sequences at each site stay together. At each observation count the 128 calibration sites supplied 1,024 ranks. Each rank is the model probability in cells with greater density than the true location, evaluated at the continuous true coordinate after the search. The cutoff includes order statistic 922 of 1,024, the smallest number of calibration ranks reaching 90%. The table scores those five fixed cutoffs on the other 128 sites (1,024 sequences). The calibration changes the area reported around the original location estimate.

| Satellites | Calibrated mass | Held coverage at 90% mass | Held calibrated coverage (95% site bootstrap) | Median 90% area (km²) | Median calibrated area (km²) | Median paired area multiple |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 92.158% | 88.0% | 88.8% (86.7%–90.6%) | 1,865,808 | 2,012,223 | 1.08× |
| 2 | 97.180% | 83.2% | 88.8% (86.8%–90.6%) | 415,798 | 612,073 | 1.45× |
| 4 | 97.594% | 80.8% | 88.8% (86.8%–90.6%) | 129,442 | 197,896 | 1.55× |
| 8 | 96.707% | 80.5% | 88.2% (86.1%–90.1%) | 47,114 | 67,616 | 1.45× |
| 16 | 97.617% | 79.0% | 90.0% (88.2%–91.9%) | 18,202 | 28,265 | 1.56× |

The audit reproduced all 10,240 original nominal-region areas and coverage indicators on the same 0.25° surface grid. Each interval resamples the 128 held sites with replacement 5,000 times, carrying all eight realizations at a site together and conditioning on the chosen cutoffs. Coverage describes these simulations, catalog epochs, error donors and the shared-clock method. The same finite residual libraries recur in both sets. A regional guarantee, an individual-site guarantee, or an external-world confidence level would require independent observations at those levels.

[Machine-readable summary](calibration.json) · [Every rank and area](calibration-ranks.csv) · [Reproduce](calibrate.py)
