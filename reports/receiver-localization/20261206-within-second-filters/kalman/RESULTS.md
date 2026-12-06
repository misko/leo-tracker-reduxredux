# Within-clip Kalman experiment

Sixteen archived one-second recordings carried RF in all four 250 ms quarters. Each came from a different acquisition cycle and had a different position-based satellite association. A salted hash selected them from 77 eligible clocks across 73 recordings. The exact physical frame assignment and native carrier evidence were held fixed across models. [Protocol](PROTOCOL.md) · [Cohort](roster.csv)

Each quarter supplied a separately fitted position and velocity on each held fold’s training complement. Of 256 possible local fits, 252 supplied a state. The forward filter initialized once per fold. It accepted 160 later updates, rejected 28 inconsistent estimates, and had four unavailable local fits. A forward forecast could begin after the first completed quarter. Of 9,281 eligible native held frames, 2,043 were in the first quarter and another 36 lacked a same-quarter local fit. [Quarter fits](local/) · [Per-scan metrics](per-scan.csv)

| Estimate | Qualified held target sign agreement, all XYZ | Middle indices 16–42 | Median 3D position discrepancy with causal TLE | Median 3D velocity discrepancy |
|---|---:|---:|---:|---:|
| FULLSAMP07 whole burst | 70.95% | 75.06% | 4,805 m | 5.23 m/s |
| Independent fit of the held frame’s quarter | 69.64% | 72.15% | 5,633 m | 6.30 m/s |
| Forecast from last available completed quarter | 68.32% | 69.09% | 5,633 m | 6.69 m/s |
| Forward extended Kalman forecast | 66.85% | 65.68% | 5,633 m | 8.20 m/s |
| Offline Rauch–Tung–Striebel smoother | 66.92% | 65.78% | 5,633 m | 7.31 m/s |

The table uses 7,202 identical randomly held frames for every method. The forward comparison uses earlier training observations and the offline comparison can use training observations throughout the clip. Across all 9,281 frames, including the first quarter, the offline smoother matched 67.05% of qualified signs and FULLSAMP07 matched 71.04%. Indices 0–15 agreed around 50% in every model. The three misplaced controls had 49.65% to 50.09% agreement over all indices and methods. [Whole-clip comparison](offline-full-clip.csv) · [Scores by quarter](per-quarter.csv)

The 95% scan-bootstrap interval for the forward EKF’s loss relative to predicting from the latest completed quarter was 0.96–1.97 percentage points. The interval for the smoother’s loss relative to the whole-burst fit was 3.38–4.65 percentage points. This pilot used fixed observation variance floors and selected recordings with continuous coverage. TLEs were available only for post-fit comparison and their spacecraft association was position-based. [Bootstrap intervals](paired-bootstrap.json) · [Quarter plot](within-clip-kalman.png)
