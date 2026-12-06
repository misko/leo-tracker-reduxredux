# Joint clock-error donors

The corpus has 160 earlier one-second clocks associated by position to 132 distinct candidate spacecraft. Each row of [noise.csv](noise.csv) comes from the same quadratic frame-timing fit at the acquisition midpoint. Its two errors are the apparent rate and acceleration minus their respective geometric values from a causal TLE and the surveyed rooftop. Errors enter a simulator by adding the pair to the simulated true range rate and acceleration. The level retains its observed clock bias. The sign convention is positive receding after applying the empirical timing sign.

The reference calculation uses the roof GPS, associations and TLEs for these older simulations donors. No receiver map, carrier calibration, or empirical orbit-fit coefficient enters the six target observations. Unresolved spacecraft timing, possible association mistakes, geometry, clock error, timestamp error and TLE error all contribute to the donor distribution. Transferring it to arbitrary locations assumes comparable signal selection and receiver/transmitter behavior.

Deterministic hashing partitions spacecraft into 66 calibration and 66 independent test spacecraft before examining errors. The hash-selected [representatives](noise-per-spacecraft.csv) are real measured pairs. For the full file use the within-split weights to sample each spacecraft equally. Never sample the two columns separately. If testing a fitted joint noise model, estimate it on calibration spacecraft and simulate observations from test spacecraft. Repeated draws from these donors do not constitute new independent RF measurements. The target set and these donors have no candidate spacecraft in common.

| One actual pair per spacecraft | Calibration | Test |
|---|---:|---:|
| Median raw level error (m/s) | −253 | −242 |
| 90th percentile absolute level error (m/s) | 537 | 614 |
| 95th percentile absolute level error (m/s) | 1,688 | 1,219 |
| Absolute level error exceeding 1,000 m/s | 5/66 | 4/66 |
| 90th percentile absolute slope error (m/s²) | 20.2 | 21.0 |
| Rank correlation between errors | 0.47 | 0.41 |

[Replay](make_noise.py) · [Distribution and covariance by split](noise-summary.json)
