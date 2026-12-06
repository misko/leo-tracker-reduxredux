# Particle uncertainty on the reserved rooftop scans

Refreshing the candidate trajectories after three-quarters of a second improved held-frame predictions during the recording. On completed recordings, refreshing from the full training fold brought the filter up to the accuracy of the batch solver. Replacing the prior population won the development selection for both phases. The 750 ms update was available for 838 of the 2,730 forward-scored frames.

| Confirmation metric | Prior tuned PF | Updated PF | FULLSAMP07 |
|---|---:|---:|---:|
| Forward agreement | 67.43% | 67.70% | 68.55% |
| Completed-clip agreement | 69.09% | 70.45% | 70.39% |
| Completed-clip bits 16–42 | 71.22% | 74.23% | 74.24% |
| Completed-clip bits 0–15 | 50.02% | 50.26% | 50.02% |
| Completed-clip Brier score | 0.2982 | 0.2405 | — |
| Median 3D position discrepancy | 5,077.14 m | 5,077.29 m | 5,077.29 m |
| Median 3D velocity discrepancy | 5.9525 m/s | 5.9527 m/s | 5.9527 m/s |

Across the six reserved groups the updated PF supplied 133 additional net matched signs over FULLSAMP07 among 242,220 qualified signs. Its 0.055 percentage-point lead had a paired scan-bootstrap 95% interval from 0.006 to 0.104 points. After subtracting agreement at three wrong placements, the interval spanned −0.014 to +0.171 points. On bits 0–15, the change from the prior tuned PF had a 95% interval from −0.27 to +0.72 points. All three wrong placements had sign agreement near chance.

The full-window proposal uses FULLSAMP07's complete training-fold candidates. Its most heavily weighted particle reproduced FULLSAMP07's per-scan median position and velocity discrepancies exactly. Per-bit voting across that population gives different signs where trajectories disagree. A 50/50 mixture at both new checkpoints produced a lower Brier score of 0.2367 and a lower hard agreement of 70.21%. The protocol selected by wrong-placement-adjusted agreement. The orbital comparisons use the previously position-selected causal TLEs.

The replay reproduced the archived tuned PF per-scan sign counts, Brier sums, position and velocity discrepancies on both the ten development groups and the six reserved groups. These groups come from a previously studied corpus. [Protocol](PROTOCOL.md) · [Development selection](development-summary.csv) · [All confirmation arms](confirmation-summary.csv) · [Paired uncertainty intervals](confirmation-summary.json) · [Plot](particle-updates.png)
