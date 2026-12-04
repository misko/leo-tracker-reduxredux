# FS03 one-second rooftop comparison

Quadratic frame timing uncovered 11,158 additional frame starts in the same IQ. On 98 recordings, the original phase reader corroborated 84,616 additional X/Y readings on these new frames. Changing the phase reader cost 1,072 of those readings. The best-supported change for a future release is to add the quadratic timing search, retain the original phase readout and publish confidence together with the fraction of observations retained.

![Frame acquisition, additional reads and held-out motion fits](comparison-overview.png)

## Dataset and denominators

FS03 includes every verified rooftop one-second recording armed from 11:49:27 p.m. PST December 2 through 6:49:27 a.m. PST December 3, 2026, end exclusive. The 477 recordings form 159 acquisition triplets. All were on channel 2 XYZ at 60 MS/s and 30 dB manual gain. All 19,557 native science and endpoint refills passed re-verification. The analysis used 114.48 GB of contiguous science IQ. It excluded the 2.862 GB of endpoint witnesses.

The published FULLSAMP03 reports supplied the baseline. There were 280 acquired frame clocks in 236 recordings. A recording can contain more than one clock. All 241 recordings without a clock count in the recording-level distributions. Of the 280 clocks, 267 had a published X/Y trajectory. Physical frames were randomly assigned to folds across each second, with a frame's two coordinates and displaced controls kept together. Shared frames kept their baseline fold assignments for matched X/Y and Z comparisons. Confidence calibration held out entire randomly assigned recording triplets.

The previous seven-hour inventory and FS03 share 303 recordings, including the five that motivated the timing experiment. On the 174 recordings outside that earlier inventory, the added timing search found 2,815 starts and contributed 8,175 X and 9,451 Y additional conservative readings. Both groups used the same FS03 evaluation. [All 477 recording results](comparison-by-recording.csv) · [Distributions](comparison-summary.json)

## Conservative comparison with the published algorithm

A bit reading is one bit index on one frame of one clock. For example, reading X30 on 20 additional frames contributes 20 readings of one bit position. The conservative comparison retains every published FULLSAMP03 decision and only adds readings on newly detected frames.

| Quantity across FS03 | Published FULLSAMP03 | Quadratic timing added, original phase | Quadratic timing added, adaptive phase |
|---|---:|---:|---:|
| Frame starts | 50,363 | 61,521 | 61,521 |
| Starts with clean matched payload apertures | 49,580 | 60,504 | 60,504 |
| RF-corroborated X readings | 624,581 | 662,286 | 661,511 |
| RF-corroborated Y readings | 691,374 | 738,285 | 737,988 |
| Recordings gaining a conservative X or Y reading | — | 98 | 97 |
| Independently decoded spacecraft IDs | 0 | 0 | 0 |
| Complete marker-verified same-frame XYZ records | 0 | 0 | 0 |

179 recordings gained at least one frame start. The median gain across all recordings was zero, the 95th percentile was 159, and the maximum was 459. Across acquired clocks the median was six. The original and quadratic timing results were combined because the quadratic-only search missed 268 original starts. It passed 61,253 starts on its own. The wrong preamble spacing and the two displaced-time searches each passed zero times at the same quadratic search budget.

With the original phase readout, 126,565 added-frame bit predictions passed selection before consulting their target signs. The joint and SSS-17 RF readers agreed with 72.28% and 70.46% of those predictions. At the three wrong placements, agreement was 49.57–49.97%. Both readers confirmed 84,616 predictions. Each had previously supported bit position, geometry and velocity checks, three agreeing held-out trajectories, and a confidence class calibrated on other triplets. The readers share IQ. Transmitted-bit accuracy requires an independent word reference. [Confidence and coverage](confidence/confidence-and-coverage.png) · [Decision counts and coverage by recording](confidence/positive-extra-by-recording.csv)

The low-signal windows also provide information about the limit. Of the 241 without a clock, 182 contained no refined preamble pair, 56 had 1–11, and three had at least 12 that failed periodic grouping. A separate test excluded the anchor frame and searched its held-out neighbors. One recording, 20261203T144411Z-03, had nine matching neighbors and zero control matches. That short train contributed zero payload decisions to the tables.

On the original rooftop frames, X/Y bits 20–36 supplied 1,677,696 tests. Without a confidence filter, the motion prediction agreed with 61.64% of the joint-phase signs and 60.81% of the SSS-17 signs. Requiring three agreeing model fits and good opposite-axis high bits kept 21.78% of the decisions and raised agreement to 69.99% and 68.54%. A confidence rule calibrated on other triplets kept 38.69% at 69.26% and 67.96% agreement. Both axes use the other axis's high bits to estimate signal quality, so the target sign cannot select itself.

## Can we support additional bit positions?

For this test we refit a bounded quadratic X/Y trajectory on each random training complement. Each arm had the same local motion search, independently fitted wrong placements and an unchanged second phase reader. The 267 clocks had existing motion estimates for initialization. The first row below reruns the local physical fit on the original frames. It has different acceptance rules from the published algorithm, which also uses a periodic fallback.

| Local fit on 267 matched clocks | Supported X positions across clocks | Supported Y positions across clocks | Confirmed X readings | Confirmed Y readings |
|---|---:|---:|---:|---:|
| Original starts and original phase | 2,981 | 3,398 | 671,930 | 753,601 |
| Original and quadratic starts, original phase | 3,495 | 3,847 | 912,390 | 991,270 |
| Original and quadratic starts, adaptive phase | 3,504 | 3,840 | 916,408 | 993,535 |

With original phase, 96 clocks gained X positions, 155 tied and 16 lost positions. For Y, 99 gained, 148 tied and 20 lost. The three displaced payload placements supported zero X/Y indices on both readers. On eight previously unfitted clocks that crossed the minimum frame count, a separate from-scratch FULLSAMP03 run supported one constant Y position on 41 frames. None passed a velocity-quality gate. The eight are outside the matched refit table. The refit and conservative decision counts answer different questions and must be reported separately. [Per-bit distributions](timing/timing-and-refit.png) · [Support and losses at each index](timing/refit-bits.csv)

An additional test confined to newly detected frames asked which previously unsupported positions could predict held signs. Original phase yielded seven X and six Y clock/bit pairs across nine clocks, with zero passing pairs on any displaced control. Bit 23 was the lowest. These exploratory discoveries are outside the conservative totals. In the timing-union refits neither axis supported bits 0–15. For the frozen trajectories, the original and adaptive readouts each agreed with about 50.015% of predictions on those bits. On an independent 50 ms raw-IQ reference, both read all 1,536 available XYZ signs correctly across eight parity-checked frames, including the low bits. Both results held with the measured receiver magnitude response applied. [Reference measurements](phase/public.json) · [Rooftop phase study](phase/phase-comparison.png)

Changing the carrier smoothing width per frame used only known preamble tones. Separate reserved tones tested the resulting estimate. Mean normalized squared error increased from 0.840 to 0.849. Adaptive phase produced slightly more local-refit readings but fewer conservative readings. A paired bootstrap over recording triplets gave 1.01–3.74 fewer conservative X/Y readings per recording at 95% coverage. For operational use, retain the original phase reader.

**A separate public pass distinguishes direct bit reading from motion prediction.** Seven complete one-second intervals contained 501 unique, parity-checked, 24-byte-layout records eligible for scoring. We first fit on the public receiver's equalized in-band RF tones and froze the random-held predictions, then opened the word labels. On bits 20–36 across X and Y the motion model scored 81.07% on all eligible decisions and 91.48% when all three held predictions agreed, retaining 72.63%. On bits 0–15 the corresponding accuracies were 50.01% and 50.36%. Direct RF signs matched every scored low bit on those labeled records. This single pass shows the motion model can improve middle-bit predictions and that direct demodulation can resolve low bits at sufficient signal quality. Its seven intervals share a spacecraft, receiver and equalization, so absolute accuracy of the rooftop two-reader confidence rule remains uncalibrated. [Public-pass counts](confidence/public-pass.json) · [Per-interval results](confidence/public-pass-bins.csv)

**Z and ID.** With shared random folds, the number of conditional constant Z clock/bit pairs rose from 2,242 to 2,512 under original phase. That is 352 newly supported, 82 dropped and zero shared positions reversing sign. Adaptive phase supported 2,530, with more overlap between the two readers' wrong-placement detections. These measurements establish repeatable individual signs under the assumed 24-byte directory layout. The marker check passed on zero frames. The nominal 16 ID carriers were outside the guarded passband on every evaluated frame. [Z results and control counts](phase/z-paired-summary.json)

## Position, velocity and line-of-sight speed

Constraining the capture epoch with verified refill-return times reduced median UTC half-width from 1.343 s to 0.307 s. For the same 40 position-selected orbital candidates under both epochs, median XY position discrepancy fell from 7.29 to 1.95 km and median XY velocity-vector discrepancy from 5.17 to 2.17 m/s. This improvement comes from placing the RF measurement at a better orbital epoch.

Fixing the corrected epoch and its 50 candidate associations isolates what the RF motion refit contributes. Median XY velocity-vector discrepancy was 2.66 m/s for published FULLSAMP03, 2.34 with a refit on original frames, 2.27 with added frames and original phase, and 2.30 with added frames and adaptive phase. The 90th percentile fell from 6.31 to 5.23 m/s. Median XY position discrepancy was 2.445 km throughout. On the individual clocks the timing-union comparison improved 23 of 50 velocity discrepancies and the median paired change was effectively zero. The difference between the two cohort medians does not establish a typical per-clock velocity gain. None of these 50 associations had an independent RF ID. [Same-epoch refit distributions](speed-refit-distributions.png) · [Conditional orbital comparison](speed-refit-distributions.csv)

The available independent ID calibrators used a different IF. No independently ID-confirmed XYZ-tuning recording was available among 315 earlier XYZ recordings or the 477 FS03 windows. On 40 common candidates at the corrected epoch, changing the cross-tuning offset from the historical 16-clock median to the last three donor recordings gave cyclic-prefix and preamble median line-of-sight discrepancies of 65 and 67 m/s. The 16-clock reference gave 135 and 137 m/s. Two simultaneous clock pairs gave cyclic-prefix differential discrepancies of 11.9 and 19.0 m/s. They had overlapping signals. A contemporaneous, same-tuning independent reference would be required to validate absolute range rate on these recordings. [Epoch and historical ID calibration distributions](speed-distributions.png)

On the public pass, choosing the same number of middle-bit decisions uniformly within each bit, axis and one-second interval scored 89.39%. The unanimity filter's 91.48% gives a gain of 2.09 percentage points at matched coverage and bit mix. [Accuracy by bit index](confidence/public-pass.png) · [Per-bit table](confidence/public-pass-bits.csv)

The clock-by-clock velocity comparison includes the number of material gains and losses, plus a whole-triplet bootstrap interval for the median paired change. [Paired velocity changes](speed-refit-paired.csv)
