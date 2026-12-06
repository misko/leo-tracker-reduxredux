# Receiver localization with FULLSAMP07 observations and ALGO08v3 fast scans

**ALGO08v3 delivered the more accurate positions on the physical rooftop.** With the same roof and the same 25 × 25 km prior, its median error was **0.814 km** across 425 fixes from 455 fast scans. Our receiver estimate using FULLSAMP07 measurements had a median error of **8.148 km** on six selected one-second recordings. The center of the supplied box was already **8.193 km** from the reference. The six short recordings typically gave little additional information about which part of that box contained the receiver.

The larger multi-satellite experiment answered a different question. With a uniformly placed 50 × 50 km prior and sixteen usable one-second observations from different emitters, the median fell from **20.036 to 12.986 km** across 2,048 *simulated* sequences. The six actual rooftop clips were taken at different times and do not form a sixteen-emitter observation sequence. [50 km study report](../20261206-multisat-receiver/box50/REPORT.md) · [Physical rooftop comparison](rooftop/README.md)

## What happened on the same roof?

| Physical input and estimator | Geographic prior | Positions / assigned | Median error on positions | 90th-percentile error | Within 5 km / assigned |
|---|---|---:|---:|---:|---:|
| Supplied center alone | Same center for both widths | — | 8.193 km | 8.193 km | 0% |
| FULLSAMP07 inputs, one-second posterior mean | 25 × 25 km | 6 / 6 selected | 8.148 km | 8.711 km | 0 / 6 |
| FULLSAMP07 inputs, one-second posterior mean | 50 × 50 km | 6 / 6 selected | 8.681 km | 10.122 km | 0 / 6 |
| ALGO08v3, fixed calibration (c=0) | 25 × 25 km | 425 / 455 | 0.828 km | 1.857 km | 421 / 455 |
| ALGO08v3, fitted calibration (c) | 25 × 25 km | 425 / 455 | 0.814 km | 1.868 km | 421 / 455 |

The reference in all five rows is the operator's recorded station location. The six December clips had usable states and timing observables before enrollment. The historical November DS30 cohort includes all 455 recordings, including 15 withheld fixes and 15 solver failures. The median DS30 capture spanned 301 s. At the 10 km threshold the prior center already succeeds on this roof, which makes the 5 km threshold more informative. [Per-clip results at 25 km](rooftop/recordings.csv) · [Per-clip results at 50 km](rooftop/recordings-50km.csv) · [Frozen DS30 recording ledger](../../ALGO08/v3/ds30-full-successor/recordings.csv)

![Physical rooftop success by distance threshold and simulated receiver error as distinct observations accumulate](comparison.png)

## What changes if we give ALGO08v3 the 50 km prior?

We reran the installed, hash-verified release on original edge-pilot I/Q. Each pair used identical samples, catalog, box center and solver settings, with full side length changed from 25 to 50 km.

* **DS30-0016, a recorded fix.** Both widths gave exactly **1.644 km** error with fixed calibration and **1.661 km** with fitted calibration. The detector packet and observation assignments agreed. The solver used **109 observations across three tracks from two satellites** over a 35.74 s delivery span. In this example a time series from two satellites carried considerably more measurements than two one-second rate/acceleration pairs. [Raw replay results](replay/replay.json)
* **DS30-0107, a historical withdrawal.** Both widths returned no fix. There were 27 valid windows over 1.38 s and zero accepted detector points. The recorded reason was `no_active_curvature`. These two replays check sensitivity to prior width for one positive case and one withdrawal. A 50 km full-cohort fix rate has yet to be measured. [Withheld replay](replay/withheld.json)
* **Same-sky counterfactual.** We also simulated 128 emitter sequences at the time and site of DS30-0016 with its actual 50 km box. At that epoch 483 eligible satellites were above the horizon. The sixteen-emitter Student estimate had **10.02 km median error** and **17.88 km 90th-percentile error**. It beat the already close center in **48/128** trials. The input here is synthetic FULLSAMP07-like RF drawn at the same sky geometry. Only the ALGO08v3 result above uses this recording's actual waveform. [Counterfactual results](replay/same-sky.json)

## Frequency agreement and position accuracy

Across the 425 returned ALGO08v3 fixes, fitting (c) moved median per-recording RF RMS from **115.604 to 115.589 Hz**. The number of assigned recordings within 1 km rose from **258/455 to 266/455**. Among the 298 fits with lower RF RMS, 124 moved farther from the rooftop reference. The fixed and fitted arms share the release, offered observations, candidate source and budget. Their accepted observations can differ. On DS30-0016 the accepted assignments were identical in both arms. Their assigned-observation RMS fell from 106.837 to 106.555 Hz and their position error rose from 1.644 to 1.661 km. [Paired calibration statistics](rooftop/summary.json) · [Matched assignments and both RF metrics](replay/replay.json)

## Interpretation

ALGO08v3 uses repeated edge-pilot Doppler measurements, causal catalog trajectories and a regional solver. The one-second approach uses a noisy satellite position and velocity estimated from the downlink plus the receiver's apparent range rate and acceleration. It fits a common clock across emitters and downweights outlying RF observations. Multiple distinct emitters help in simulation. On the physical rooftop the longer edge-pilot records currently provide the stronger demonstrated receiver fixes. A numerical improvement factor attributable solely to the solver would require matching observations, elapsed time, orbital information and prior across both methods. The archived I/Q products for these cohorts do not provide that match. [Frozen ALGO08v3 release](../../ALGO08/v3/README.md) · [Receiver observation model](../20261206-multisat-receiver/noise/NOISE.md)
