# FULLSAMP06 one-second trajectories

The scheduled receiver fits each acquired clock with an Earth-fixed X/Y/Z trajectory. The default profile is `original_first_symmetric_xyz`. It keeps each available `velocity_raw_deep` fold state, including its soft orbital prior and its training-only alternate X/Y velocity seed. On an eligible fold without a paired original seed it tries the symmetric coordinate-prefix search with amplitude-bounded signs on all three axes. Each complete fit supplies all three coordinates for that held fold. Both searches use only training-fold RF data, site geometry and common orbital physics.

The original search seeds X and Y from RF, proposes Z on ellipsoidal height shells, and derives candidate Vz from tangency and an allowed height rate. Its alternative velocity seed also starts with X and Y. Later refinement applies the same grid to all axes. The fallback starts from measured coordinate bits on each of X, Y and Z and uses the same search and scoring rules for each. The reference reader used to **grade** predictions preserves the original short-preamble readout, phase-normalized for X/Y and amplitude-bounded for Z. The axes also occupy distinct carriers in the recorded passband.

## Replay

Use the station Python environment, with NumPy and a C++17 compiler on PATH. The C++ scorer builds in a temporary directory. For verified one-second rooftop IQ, give the existing profile analyzer a fresh output directory.

```sh
python -m tools.analyze_rooftop_profile "$recording" --output "$new_report"
```

The analyzer seals the authoritative joint ledger in `full/fullsamp06.json`, alongside `full/fullsamp06-fallback.json` and its PNG. Read each clock's `trajectory` for selected fold states, frame sources and joint positions. For added frames the evidence includes nominal target qualifying/matched masks (bit 63 through bit 0), and totals for the target and three displaced controls. A sign match is one held RF observation. Population-supported bit indices require a separate comparison over recordings. A scan with no acquisition has an empty clock list. Frames without complete nominal D24 observations for both phase readers and the three control placements remain outside the paired test. To reproduce the historical shadow experiment in a fresh directory, pass `--fullsamp06-shadow`.

For an exported native D24 clock, select a candidate profile through the benchmark CLI.

```sh
python -m tools.fullsample_benchmark.fullsamp06 "$clock_npz" --output candidate.json
python -m tools.fullsample_benchmark.fullsamp06 "$clock_npz" --profile refined --output reference.json
```

The default benchmark fits fresh seeds from the supplied data. To replay the frozen reference start, pass both `--seeds "$fold_seed_npz"` and `--seed-sha256 "$expected_digest"`. The runner checks the seed file digest, originating input digest, recipe, frame times, counters, fold assignments and clean-frame mask.

| Profile | Starting trajectory | Local grid and weights |
| --- | --- | --- |
| `refined` | Original joint fit | Five refinements with original weights |
| `velocity` | Guarded second X/Y seed | Five refinements with original weights |
| `raw_deep` | Original joint fit | Eleven additional refinements with original weights |
| `velocity_raw_deep` | Guarded second X/Y seed | Eleven additional refinements with original weights |
| `carrier_deep` | Original joint fit | Eleven additional refinements with calibrated weights on bits 0–15 |
| `both` | Guarded second X/Y seed | Eleven additional refinements with calibrated weights on bits 0–15 |

## How to read the output

All four outer random folds use FULLSAMP05's physical receiver-millisecond assignments. Each fit requires at least 24 finite frames and two in each fold. The alternate seed competes on a random inner partition and again after refitting on its outer training data. It must improve agreement at indices 30–45 and the target's margin over displaced controls in both comparisons. The orbit model includes site visibility, orbital height, speed and radial-velocity priors. It uses measured Z signs and derives Earth-fixed curvature from each seed. Causal TLE comparisons occur after the fit.

For each held frame `candidate_xyz_m` is the predicted IEEE-754 binary64 position in metres. The `states` array records the per-fold seed decision and each trajectory's position, velocity and acceleration at the 0.5 s epoch. `held_frame_bit_counts` assesses predictions against both unmodified phase readers on the target, following symbol and two displaced controls. A reference sign qualifies when both readers agree with magnitudes of at least 0.55. `candidate_gain_vs_refined` and `candidate_loss_vs_refined` count changes in correctness on the same frames. Count arrays index placement, axis X/Y/Z and bit LSB 0 through MSB 63. High agreement at a given index can coexist with an ambiguous full word. The forward fit requires independent evidence for complete-word verification.

## Ten-hour qualification

The December 4–5, 2026 cohort in `20261205-fullsamp06-factorial` included 1,122 recordings. All arms used the same 155,074 randomly held frame observations from 728 clocks, 581 recordings and 261 capture triplets. The reported spans require positive simultaneous 95% lower bounds for agreement over chance and over each of three wrong placements, resampling capture triplets. They describe pooled bit support across recordings.

| Profile | Supported X / Y / Z, from MSB 63 | Median / P90 absolute Vz discrepancy |
| --- | --- | --- |
| Refined reference | 63–20 / 63–19 / 63–19 | 5.33 / 685.83 m/s |
| Calibrated extended grid | 63–20 / 63–18 / 63–19 | 5.33 / 685.83 m/s |
| Second seed only | 63–20 / 63–18 / 63–19 | 2.44 / 7.32 m/s |
| Raw extended grid | 63–20 / 63–18 / 63–19 | 5.33 / 685.83 m/s |
| Second seed plus extended grid, either weight set | 63–18 / 63–17 / 63–17 | 2.44 / 7.32 m/s |

The six added indices are X19, X18, Y18, Y17, Z18 and Z17. No previously supported index disappeared. The 134 clocks used for Vz had four valid fold estimates and 102 candidate spacecraft IDs inferred from earlier X/Y positions. The comparison uses the causal TLE at the midpoint. This same cohort motivated the second-seed search. The Vz tail and the gain in sign prediction need replication with independent associations.

The calibrated profiles also report `conditional_low_direct_counts` by placement, axis and bit for 0–15. Validation froze per-axis direct thresholds on separate labeled examples. On four held public words in 15 held rooftop backgrounds, coverage increased from 17.22% to 63.42%, with errors among accepted calls rising from 3.83% to 4.54%. Both phase readers use the same IQ. Rooftop direct-bit truth remains unknown, and no 0–15 index passed the held trajectory-support test.

The research run records inputs in `20261205-joint-xyz-ablation/inputs`, paired fold fits in `fits`, and the six-way score ledger in `20261205-fullsamp06-factorial/folds/score`. Companion tables `results/bit-outcomes.csv`, `results/causal-orbits.csv`, `results/orbit-summary.csv` and `carrier/known-test-summary.csv` hold the matched contrasts and independent direct-read checks. Replay uses the versioned scorer and calibration artifact alongside the module.
