# What two phase readers can tell us about an uncertain coordinate bit

On six reserved recordings, the two phase readers agreed on 58,822 of 58,961 strong low-bit signs at the expected position field. They also agreed on 52,932 of 53,093 strong signs from the following OFDM symbol. Both readers process the same IQ. Their agreement measures reproducibility of the observed sign, including when they are pointed at an unrelated symbol.

| Coordinate bit positions | Expected symbol | Following symbol | Displaced 342 µs | Displaced 620 µs |
|---|---:|---:|---:|---:|
| 0–15 | 99.76% | 99.70% | 79.07% | 79.78% |
| 16–42 | 99.71% | 99.60% | 75.42% | 74.47% |
| 43–63 | 99.71% | 99.61% | 74.35% | 75.01% |
| All 64 | 99.72% | 99.63% | 76.02% | 75.99% |

Every numerator counts observations on which both readers had absolute soft score at least 0.55 and agreed in sign. Each denominator includes all observations meeting the amplitude requirement at that placement, including sign disagreements. Counts pool X, Y and Z over the 2,730 physical frames from the matched filter comparison. In each 64-bit coordinate, bit 63 is the MSB and bit 0 is the LSB. The group 16–42 is the band used for the prior within-clip PF likelihood.

The following symbol and two displaced-time samples test the sensitivity of reader agreement to placement. Emitted coordinate words are unknown on these recordings. Estimating bit correctness requires independently validated payloads. Predicting signs on withheld frames is a complementary test of how reproducibly a trajectory explains the measured RF.

Run `/opt/leo-xyz/runtime/venv/bin/python reader_agreement.py` in this directory to rebuild the two count files. The loader verifies the two input archives against their recorded hashes. The comparison checks slot, fold and hardware counter against the original matched evaluation. [Aggregate counts](counts.csv) · [Per-recording counts](per-scan.csv) · [Replay script](reader_agreement.py)
