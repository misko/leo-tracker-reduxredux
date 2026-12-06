# Sequential particle weights inside a one-second rooftop recording

Thirty-one of 32 hash-selected clips produced a forecast after the first 48 training frames in each random fold. The comparison covers 10,109 identical held frames and 905,677 qualified target signs. Each forecast used only preceding training carriers from its own clip. FULLSAMP07 used its usual full-clip training complement. All three methods shared the archived frame synchronization and RF extraction.

| Measure | FULLSAMP07 | Initial particle weights held fixed | Sequential weights |
|---|---:|---:|---:|
| Held target agreement, all qualified signs | 70.375% | 63.243% | 63.520% |
| Held target agreement, bits 16–42 | 74.443% | 58.423% | 59.141% |
| Held target agreement, bits 0–15 | 49.903% | 50.061% | 49.944% |
| Median scan 3D position discrepancy from candidate causal orbit | 3.440 km | 4.149 km | 4.149 km |
| Median scan 3D velocity discrepancy from candidate causal orbit | 4.22 m/s | 35.12 m/s | 33.76 m/s |

Updating weights improved overall held target agreement by **0.277 percentage points** compared with the identical frozen bank. The 95% interval from resampling acquisition cycles was +0.152 to +0.396 points. Subtracting the mean change at the three wrong placements gave a 95% interval of +0.164 to +0.439 points. After 256 or more new training frames, updated weights improved held agreement by 0.588 points across 1,853 held frames. The sets of contributing clips vary by time and update count.

Probability calibration deteriorated. The average target Brier score rose from 0.270 to 0.318, where smaller is better. A typical bank contained 185 particles, with median final effective particle count of 2.12. One early hypothesis and its small perturbations can dominate even when the filter misses the trajectory. Position and velocity use the highest-weight physical particle. Hard bit calls use the weighted majority for each carrier. Candidate orbit identities were originally associated by position and are conditional references.

[Timing and velocity plot](forward-filter.png) · [Protocol](PROTOCOL.md) · [Detailed results by XYZ, bit band, placement and time](summary.json) · [Source](evaluate.py)
