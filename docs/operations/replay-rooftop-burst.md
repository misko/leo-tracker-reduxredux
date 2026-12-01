# Replay a rooftop ID burst

Run the command from the repository root with its Python environment. It reads a sealed rooftop `.20` recording at 60 MS/s complex, 56 MHz configured bandwidth, and 200 ms duration. The decoder uses the receiver's verified ID tuning for channels 1–4. The historical channel 2 tuning is 1328.046875 MHz nominal IF. Both manual gain and AGC recordings use this input format.

```bash
.venv/bin/python tools/replay_rooftop_burst.py \
  /srv/bulk/leo/research/20261129-roof20-manual-id-200ms/burst-004 \
  --output /tmp/rooftop-burst-004-random-linear
```

The input directory holds `capture.json`, `verified.json`, and the eight science refills. The replay checks their hashes, the hardware counters, and the endpoint witness recorded in the receipt. All signal and payload results are computed from the IQ. The command runs offline. Choose a separate local output directory for each burst.

## Reading the results

- **summary.md** shows tested slots and controls for each clock, the IDs read in both random frame groups, and the number of tested and reliable bits by coordinate axis.
- **synchronization.png** plots preamble scores, the correction applied to the received frequency, and the timing adjustments.
- **random-linear-fits.png** plots each test frame's carrier correction, its random fold and the descriptive line fitted over the full recording.
- **payload.png** plots usable coordinate epochs and the pass/fail status of the tested bit positions.
- **frames.csv** lists each predicted opportunity, the original and refined starts where available, both preamble scores, and the matched controls.
- **analysis.json** retains input hashes, the holdout method and seed, each clock's four training fits and full-window fit, each slot's fold and measurements, and ID and coordinate decisions. **sha256.json** seals all six products.

The search locates pairs of preambles and groups them by measured frame clock. For each clock, it assigns all nominal opportunities to four balanced random folds keyed by the recording directory name, clock number and seed 20261130. Three folds supply the frame arrival phase, period and linear carrier fit. Each slot in the fourth receives a frequency prediction from that fit. The receiver tests three arrival times spaced by ⅛ sample (2.083 ns) and applies the same frequency to one wrong-spacing and two off-time controls. Both preambles must individually score at least 0.25 and sum to at least 0.70. A clock can have missing or untestable slots. The dashed whole-window line describes the signal after validation. A window with no established clock gets a report and figures explaining the unavailable measurements.

ID and XYZ have separate checks. The four reported sets are the original integer starts, all refined detections, newly recovered detections, and previously detected starts that also pass after refinement. These sets overlap. Within each set, the ID decoder requires agreement across two balanced random groups of eligible physical frames and across equal and synchronization weighting. Each low-15 read and the sixteenth-bit check use the same grouping and matched controls. The XYZ stack takes its sign from one pair of random synchronization folds and checks it in the complementary pair. Each complete frame keeps its target and controls together. The sign-flip null flips neighboring observations together in 12 physical time bins to account for correlated noise. Each occupied bin contributes to either or both random groups. The test corrects for the searched bits and the specified campaign size. The default `--family-size 24` covers 24 searched clocks or recordings. Each ID and XYZ result records its group membership.

## Verification and reruns

On burst 004 the command measures 117 original starts, 149 refined detections and zero passing controls out of 450. The full-window received offset is −83.50 kHz at the midpoint with slope +12.50 kHz/s. Its digital correction falls from +84.75 to +82.25 kHz across the 200 ms window. Both random ID groups support 31334 on the original starts. The full set of refined starts abstains on ID. It provides 137 usable XYZ frames and zero bits pass the campaign-adjusted test.

Rerunning the same command recomputes the analysis and verifies the existing files byte for byte. The script publishes a complete directory only after all products render and hash successfully. Use a fresh destination to retain two different versions. To run the end-to-end regression against burst 004, use the command below. Set `LEO_ROOFTOP_REFERENCE_BURST` if the same reference capture is mounted elsewhere.

```bash
.venv/bin/python -m pytest -q tests/tools/test_rooftop_burst_reference.py
```

## Scheduled manual-gain and AGC payload reports

The scheduled worker analyzes each verified 200 ms window independently, including windows recorded in the same three-burst cycle. To replay a window manually, pass its recording and a dedicated output directory.

```bash
.venv/bin/python tools/analyze_minute_burst.py RECORDING --output REPORT
```

The worker checks the capture manifest, verification receipt and eight science refill digests. It acquires frame clocks directly from the IQ. A completed report appears in one directory rename. Rerunning against an existing report verifies its source, file lengths and checksums. The manifest digest in `summary.json` links to the capture state used by the WebUI.

| Artifact | Interpretation |
|---|---|
| `clock-NN-xy-motion.png`, `clock-NN-xy-motion.json` | Per-clock X/Y predictions on randomly held-out frames, including the fixed and moving coordinate comparisons. See the [upper-27 comparison](rooftop-minute-analysis.md#upper-27-random-frame-x-and-y-comparison). |
| `velocity-prior.json`, `clock-NN-velocity-prior.json` | FULLSAMP01 all-64 X/Y motion results, including seeds, physical frame assignments, held predictions and control evidence. |
| `xy-motion.png` | Motion-fit status for a recording where no frame clock qualified. |
| `random-linear-fits.png` | Random test-frame predictions and the whole-window digital frequency correction for each clock. An explicit status image is available when the receiver finds no clock. |
| `overview.png`, `synchronization.json` | Frame starts, digital correction and controls. A quiet window gets a `no_clock` report when no periodic clock qualifies. |
| `clock-NN-bits.png`, `clock-NN-frames.csv` | One row per opportunity. The 17-carrier phase measurement runs from −1 (favors one) to +1 (favors zero). Blank cells lack a measurement. ID runs from ID15 (MSB) to ID0 (LSB). X runs from X63 (sign/MSB) to X0 (LSB). |
| `joint_X*`, `joint_rank_X*` in the frame CSV | A separate 129-carrier phase estimate with an X-bit strength ranking. Rank 1 has the largest absolute in-phase matched product in that frame. The signed scores and ranks describe the received tones. Neither is a calibrated bit probability. |
| `clock-NN-consistency.png` | Each measured sign compared with a sign learned on the other random frame folds. |
| `clock-NN-motion.png`, `clock-NN-fits.json` | Predictions for randomly held-out frames from the X63–37 motion fit, with controls and coverage status. |
| `clock-NN-id.json` | Full and partial spacecraft-number decisions from integer seeds and refined starts. Each read checks agreement across randomized groups of physical frames. A full ID requires at least one gated 16-bit decision and agreement among the available gated reads. |
| `stable-x-random.json` | For each clock with at least 24 clean frames, the static sign for a given X bit and placement must agree across all 12 training fits. Its signed score must be positive and exceed all three independently fitted controls on every held-out fold. Within each placement, a sign-flip test takes the maximum statistic across bits and estimators. It uses the larger p-value from random groups and adjacent-frame noise clusters, then applies a Bonferroni correction across clocks. The file records seeds, physical frame slots, group memberships and weakest passing margins. |
| `stable-x.json` (earlier reports) | Block-based stable-X tests with a within-recording correction across bits, placements, estimators and clocks. |
| `summary.json`, `sha256.json` | Per-clock IDs, qualified stable X bits, independently gated full X words, exploratory motion fits and output hashes. An orbital catalog is unnecessary for these measurements. |

For deployment, `tools/analyze_minute_burst.py --runtime-files` lists the repository files the worker uses. Preserve their relative paths. Use the project Python environment, a C++17 compiler with OpenMP, and writable space for private compiler output and the Matplotlib font cache. The fitter builds its library in a new private temporary directory for each invocation. Concurrent workers can safely process separate windows.

### Rooftop schedule on gauss

The **Minute bursts** history compares receiver power (dBFS), an estimated preamble SINR (dB),
paired preambles, synchronized frames, and payload results. Open a window for the processing
stages and control counts. A dash means the metric was unavailable or the test was unreached.

- Receiver power includes the antenna signal, receiver noise and interference. The independent
  cyclic-prefix check counts 50 ms quarters in which the expected OFDM repetition beats all
  five displaced controls. This timing structure alone cannot identify a transmitter.
- The blind detector searches both known preambles at their expected separation. A clock needs
  at least 12 compatible pairs spanning 24 ms or more. A window can contain pairs without
  establishing that clock. The detailed search also records the strongest coarse score and the
  size and duration of the best candidate group when the fitter evaluates a group.
- For an established clock the preamble SINR estimate uses all testable held-out opportunities
  having both off-time controls. If (T) and (C) are the mean squared normalized correlations
  at target and control placements, the estimate is `10 log10((T − C) / (1 − T))` dB for
  `C < T < 1`. It estimates template-aligned energy relative to residual noise, interference
  and waveform mismatch. The measurement has no independent calibrated noise reference.
- ID checks can use either the integer or refined starts. Repeated X bits and complete
  single-frame X words have separate checks. Each stable X count describes bit positions in
  a particular clock track. Individual frames in that track can provide different evidence.

New reports include a sealed `quality.json`. To add metrics to earlier reports without modifying
their published artifacts, run `tools/backfill_rooftop_quality.py` as the station service user.
Pass `--replay-acquisition` and one or more burst IDs to recover the original blind search's
intermediate scores. The replay verifies the IQ, the input report and the original detection counts.

`leo-rooftop-minute-capture.timer` runs three separate 200 ms acquisitions on rooftop .20, followed by a 60 s wait after the cycle completes. The scheduler randomizes channel and gain in balanced blocks of eight windows. An overrun retry keeps its original assignment. Both gain modes use the same decoder. Under AGC the radio can change gain within the window. The station lock is shared with fast scans. The pressure reserve is 30 GB on the mounted bulk volume. [Tuning frequencies and first-day evaluation](rooftop-minute-analysis.md)

Each verified directory under `/srv/bulk/leo/rooftop-minute/recordings` contains 48 MB of science IQ and a 6 MB endpoint witness. The hardware counters verify continuity through the end of each individual window. A DDR overrun rejects the acquisition. The scheduler records the rejection and can try a fresh acquisition up to five total attempts per window. The binding's `drop_backlog_on_overrun` option applies to its direct asynchronous streaming mode. The sealed DDR recorder handles overruns at the acquisition boundary.

The cycle identifier uses UTC. Suffixes `-01`, `-02` and `-03` identify the three independent windows. Per-window files in `states` contain the rejected-overrun count and host-clock bounds on the gap from the previous consecutive successful window. Captures, acquisition attempts, and completed reports have separate directories. A publisher takes up to three recordings in parallel and recovers its queue from the archive on restart. The WebUI's **Minute bursts** tab exposes each window's raw IQ and analysis.

On gauss, these commands show the schedule state, pause before the next RF attempt, and resume the standing schedule, respectively.

```bash
sudo -u leo /opt/leo-xyz/runtime/venv/bin/python -B /opt/leo-rooftop-minute/current/tools/record_rooftop_minute.py status
sudo -u leo /opt/leo-xyz/runtime/venv/bin/python -B /opt/leo-rooftop-minute/current/tools/record_rooftop_minute.py pause
sudo -u leo /opt/leo-xyz/runtime/venv/bin/python -B /opt/leo-rooftop-minute/current/tools/record_rooftop_minute.py arm --until-paused
```
