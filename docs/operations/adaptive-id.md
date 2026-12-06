# AdaptiveID edge and spacecraft-ID scans on Gauss

AdaptiveID chooses a Starlink channel, records its edge pilot, and then records its narrow spacecraft-ID band. Each completed pair contains both tunings, including visits where the pilot detector found nothing. Both tunings are available for independent replay. The production timer owns automatic rooftop acquisition and shares the station lock with the manual recorder.

## Scheduled ADAPTID04 Fastscan

The **Edge Doppler and ID-read CFO** figure marks each repeat-supported word at its own ID-dwell preamble frequency estimate. Diamonds identify the exact receiver lanes that confirmed the word on randomly held-out visits. Rings mark a passing edge on the same receiver in the immediately preceding dwell. Both measurements use the received-frequency sign. The display wraps both at ±113.636 kHz for comparison with the edge plot. The unwrapped values are in `edge-lanes.csv` and `per-receiver-words.csv`. ID preamble refinement uses a 25 kHz grid. The saved value is the median of the smoothed estimates at measured frame starts in that dwell. Crosses show other ID dwell estimates with at least four measured starts. The estimate combines Doppler with transmitter and receiver frequency-reference errors.

The Gauss scheduler uses rooftop .20 in dual receive mode. Each five-minute session loops through CH1 lower edge, CH1 ID, CH2 lower edge, CH2 ID, CH3 lower edge, CH3 ID, CH4 lower edge and CH4 ID. Each of the eight preloaded profiles retains 20 ms at 10 MS/s with an 8 MHz RF filter and manual 32 dB gain on both receivers. The firmware enforces a 20 ms post-retune guard. The next run starts one minute after replay and publication finish.

The **Adaptive ID scans** view shows the measured pilot frequency offsets on each receiver, retained and skipped dwells, hardware-counter cadence, measured preamble starts, candidate ID words and independent confirmation counts. Short visits span about 15 frame periods. The 16-slot standard reader therefore cannot qualify an individual ID. ADAPTID04 records a candidate when two separate physical visits on the same channel within 30 seconds agree on the low 15 bits, each has four or more measured starts, and the wrong-placement checks pass. Confirmation requires another matching visit held out from the random discovery set. Both simultaneous receiver lanes stay together during splitting. A low-15 word requires separate evidence to associate with a catalog spacecraft or pilot Doppler track.

The cycle spools native segments in `/srv/postgres-nvme/leo-adaptive-id04/pending`. It releases the radio before replay, verifies the copied files on bulk and atomically exposes the completed scan under `/srv/bulk/leo/rooftop-minute/adaptive-id`. The timer waits for the oneshot service, so an analysis backlog delays the next acquisition. A retry drains pending work before arming. The raw IQ, native receipts, PNGs, JSON report and CSVs remain together on bulk. Historic reports retain the acceptance rules of their recorded algorithm.

For initial installation, create the NVMe spool with owner `leo:leo` and mode `0750`. Stage the station release with `deploy/scripts/stage-adaptive-id-station`. At cutover, let the previous job finish, drain its spool with `tools.run_adaptive_id_cycle --drain-only`, install the versioned service, reload systemd, switch the release, restart the read-only API and enable the existing timer. For native publication recovery, `tools.run_adaptid04_cycle --drain-only` replays and archives pending native scans without arming the radio.

## Earlier 120 ms edge / 240 ms ID schedule

Before ADAPTID04 the timer started a balanced **16-pair** scan on channels 1–4, with lower-edge visits, manual **32 dB** gain, and a 120-second acquisition budget. Each complete scan visits every channel four times. The timer waits 60 seconds after replay, PNG publication and verified archival finish before starting another scan. The one-second, satellite-ID-only and XYZ capture timers are disabled.

The two-receiver schedule passes `--receivers both` and requires the physical v0.65 2R2T image. Both RX inputs share the LO and capture each edge and ID dwell simultaneously at 10 MS/s per receiver with 8 MHz RF bandwidth. The v2 capture manifest records `receiver_ids: [0,1]` and each time sample occupies eight bytes, ordered I0, Q0, I1, Q1 as little-endian signed 16-bit values. A 120 ms edge has 9.6 MB of science IQ and a 240 ms ID dwell has 19.2 MB. Hardware counters count simultaneous sample times. Paired native metadata verifies both lanes and their fixed gains, continuity and the endpoint witness. Older v1 recordings contain one complex receiver and can still be replayed.

The edge detector and ADAPTID02 run independently on each receiver. The web UI lists each lane’s edge decision, clock and accepted low-15 word. Matching words from the two lanes count as one visit. When the two lanes independently accept different words, both appear with their receiver labels and the joint word is left unresolved. Aggregate measured-frame totals use one representative lane per dwell. Per-lane measurements remain available in the report and evidence download.

IQ is staged under `/var/lib/leo-adaptive-id`. Each published directory under `/srv/bulk/leo/rooftop-minute/adaptive-id` contains the science and witness IQ, native metadata, capture manifest, independent replay, frame ledger in `report.json` and scan plots. Versioned releases also publish held-out bit evidence and phase diagnostics. This keeps bulk write latency outside the interval between visits. The first direct-to-bulk trial completed only two pairs within its 120-second budget and saw an ADC rail contact at 40 dB. A local 32 dB trial completed 24 pairs with six per channel.

Open [AdaptiveID scans](http://gauss:8090/?view=adaptive-id-scans) for the per-channel conditional ID values, matched/quiet yield denominators, measured frame starts and UTC-derived visit times. The timeline shows the two sequential dwells. The yield figure includes the number of eligible visits in each group. An ID read combines frames within one dwell. A measured frame carries its own sample counter, and the fitted clock can also contain unmeasured slots.

```bash
systemctl list-timers leo-adaptive-id-capture.timer
journalctl -u leo-adaptive-id-capture.service -n 20
```

To pause future captures while allowing the current scan and its archive to finish, run `sudo systemctl disable --now leo-adaptive-id-capture.timer`. Resume with `sudo systemctl enable --now leo-adaptive-id-capture.timer`.

## ADAPTID02

New scans use ADAPTID02 both for the recorder's ID decision and for independent replay. The four folds contain individual frame slots sampled across the same dwell. A seeded shuffle (20261206) assigns each slot to one fold, with sizes differing by at most one. Its complete set of ID tones, markers, preamble quality, measured-start flag and seven matched control placements travels together. At 180 fitted frame slots, each fold fits on 135 and holds out 45. Every slot contributes a held prediction exactly once per weighting method.

1. Fit the low-15 word on the other three folds with equal weights and with preamble-quality weights. All eight training fits must identify the same word.
2. Use each training word to predict its held frames. For an ID bit, form the held frame's phase reference from the seven known markers and the other 14 predicted ID signs. Excluding the bit under test from this reference lets its carrier independently support or contradict the prediction. For a reserved marker, all four reserved markers stay outside the reference.
3. Pool the signed held-frame projections across the four folds for each weighting. All 15 ID bits and all four reserved markers must support the candidate under both weightings. Fit the seven displaced and null controls independently using the identical frame assignments. A qualifying control vetoes the complete ID. The minimum clock evidence is eight measured starts and 16 fitted slots.

The web UI identifies the algorithm, displays the fold checks, and links to the versioned phase and bit plots and the compressed evidence. The evidence records the fold assignment of each slot, training and held sizes, predicted words, projections, and control checks. Same-frame and shared-phase bit summaries remain available. Every scored slot uses recorded IQ. The measured-start flag distinguishes a detected preamble from a frame time interpolated from the clock. Independent recordings can test whether a word observed in one dwell recurs.

Known preambles across the dwell establish frame timing and carrier offset before the payload split. The held-out scores test the ID and reserved markers conditional on that synchronization.

On a frozen comparison of 15 consecutive rooftop scans, 60 of 240 ID dwells had a clock. ADAPTID01 accepted 15 of those dwells and ADAPTID02 accepted 20. Both returned the same value on 13 dwells. Seven gained an ID and two lost one. All 420 wrong-placement controls abstained. Both versions recovered the CRC-verified low-15 word 31848 on the public reference. The rooftop counts measure accepted visits under the assumed record layout. [Paired raw-IQ comparison](/srv/bulk/leo/research/20261206-adaptid02-release/COMPARISON.md)

To compare versions on archived IQ, write two independent replay outputs using `python -m tools.analyze_adaptive_id RUN_DIR --algorithm ADAPTID01 --output /path/to/v01.json` and the corresponding `--algorithm ADAPTID02 --output /path/to/v02.json`. Existing sealed reports retain their original algorithm.

## ADAPTID01 (historical)

ADAPTID01 used the narrow ID reader for its capture-time channel selection. The published conditional number is the reader's low 15 bits under the D24 layout. To accept a word, the equal-weight and preamble-weighted fits on both random halves had to agree, pass the reserved markers and clear the control placements. A measured frame start alone establishes timing. It takes many carrier observations to test a word.

ADAPTID01 also reads each ID carrier twice. One estimate takes the phase of seven known markers in the same frame. The other takes the circular mean of seven-marker orientations across the other three random quarters of the dwell. Each held frame contributes to the evaluation once. Four reserved markers give an independent test with known answers. The reference word for ID-bit agreement is a joint word fitted using only the training frames. A high fraction of agreeing signs measures repeatability. It is not a calibrated probability of the transmitted ID. A separate coherent word is a diagnostic candidate. Only the accepted joint word contributes to the decoded-ID count or labels a visit active.

| Level | Evidence recorded | What to compare |
|---|---|---|
| Scan and capture | Run and pair identifiers, actual tuning, gain, bandwidth, rate, sample counters, IQ hashes, UTC arm times and edge-to-ID gap | Repeatable inputs, band placement and pairing |
| Acquisition | Channel, edge outcome, quality exclusions, matched/quiet eligible denominators, measured frame starts and clock slots | Where the pipeline lost a visit and how often an edge precedes a decoded ID |
| Complete word | Accepted low-15 value, failure reasons, marker counts in the two fits on both halves, control vetoes and separate coherent candidate when available | Distinguish a repeatable bit, a candidate word and an accepted ID |
| Held-frame validation | Random fold assignments and seed, training-only comparison words, counts for four reserved markers and 15 observed ID signs under both phase references | Known-answer marker performance and internal ID agreement with explicit denominators |
| Per bit and frame | Bit index (MSB 14 through LSB 0), both relative phases, sign counts, measured versus interpolated start, timing-track CFO and preamble quality | Weak carriers, phase noise, and disagreements that persist on directly measured starts |

Open a scan in the [adaptiveID web UI](http://gauss:8090/?view=adaptive-id-scans). The existing timeline and yield plots show detection timing and conditional yield. The bit plot compares the two phase references by bit position. The phase plot shows frame-level evidence within a selected dwell. The download `adaptid01-evidence.json.gz` contains the detailed measurements. Quiet scans retain their acquisition counts and explicitly show when phase evidence is unavailable. The report identifies the algorithm and records SHA-256 hashes for its plotted and downloadable artifacts. Earlier reports remain readable with their original evidence.

Expand a scored visit to read its zero/one votes for each bit and the agreement with training frames. A new replay of a previously sealed legacy scan can be saved outside its archive using `tools.analyze_adaptive_id RUN_DIR --output /path/to/new-replay.json` with the Python module invocation below.

## Capture geometry and channel selection

The defaults are channels 1–4, lower edges, single RX0, 10 MS/s complex CI16, an 8 MHz RF filter and 40 dB manual gain. Each pair contains **120 ms of edge IQ and 240 ms of ID IQ**. Channel 2 uses approximately 1209.6875 MHz IF at its lower edge and 1308.4766 MHz IF for ID. Select `--edge upper` to scout the upper edge while keeping each ID tuning fixed. Bank `5-8` assumes a 10.60 GHz LNB LO. The recorder retunes the Pluto IF only. Select that bank when the feed supplies the corresponding IF.

The host chooses each pair and tunes the radio twice. Each dwell has its own stream ID, acquisition timestamps, actual IF, native SPC1 sample counters, 20 ms of settling samples and an endpoint witness. Each valid edge dwell is immediately followed by an ID acquisition attempt. Scoring the edge and writing science files happen after the ID attempt. A failed ID acquisition is recorded against its edge. The measured edge-to-ID gap is available per complete pair. Historical fast-lock revisit times do not apply to this host-managed mode.

The default `--selection id-weighted` visits all four channels first. A frame lock and a control-checked ID raise the channel’s revisit weight from 1 to as much as 3. The boost decays over five seconds from the ID observation. An undecodable visit supplies no new evidence of activity. A channel due for coverage gets priority once eight pair selections have elapsed since its last visit. The ALGO08 matched pilot detector scores each 20 ms of edge IQ for later comparison. Each channel selection records its probability and reason.

Use `--selection balanced` to build the first training and evaluation sets. Every complete block visits each of the four channels once, in seeded random order. Use different seeds across runs to vary the order. Both modes acquire the ID dwell after every edge, even when an edge looks quiet.

## Historical paired-dwell commands

Run from the tracker checkout on Gauss. The same station environment supplies the metadata-enabled libiio, the pinned pilot detector and the narrow ID reader. Previewing the plan only needs the tracker environment.

```bash
.venv/bin/python -m tools.record_adaptive_id plan --bank 1-4 --edge lower --pairs 8
```

For an authorized manual collection, this invocation uses the station account and shared radio lock. The capture prints its run directory. `--seconds` bounds the run and `--pairs` limits the number of pairs.

```bash
sudo -u leo env PYTHONPATH="$PWD/src:$PWD" LD_LIBRARY_PATH=/opt/leo-xyz/runtime/venv/lib \
  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /opt/leo-xyz/runtime/venv/bin/python \
  -m tools.record_adaptive_id capture --receivers both --selection balanced --bank 1-4 --edge lower --pairs 8 --seconds 60
```

To replay, set `run_dir` to the printed directory under `/srv/bulk/leo/rooftop-minute/adaptive-id`. This writes `analysis.json` alongside `run.json` and the counter-tagged IQ. A partial pair is counted separately.

```bash
sudo -u leo env PYTHONPATH="$PWD/src:$PWD" LD_LIBRARY_PATH=/opt/leo-xyz/runtime/venv/lib \
  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 /opt/leo-xyz/runtime/venv/bin/python \
  -m tools.analyze_adaptive_id "$run_dir"
```

The narrow ID reader searches the dominant frame clock in each continuous ID dwell. A conditional low-15 result requires agreement across random subsets and marker/control checks under the assumed D24 record layout. An abstention is a valid outcome. A strong edge and a conditional ID on the next tuning establish temporal proximity on the same channel. Multiple spacecraft can be audible, so assigning the ID to a particular pilot track needs additional evidence such as compatible Doppler on repeated pairs.

## Learning an edge detector from the pairs

`id_confirmed_active` requires at least eight measured preamble epochs on the same clock and an accepted low-15 ID. `sync_only` retains visits with that lock whose ID failed the checks. `unknown` means the usable ID samples gave insufficient evidence of lock. Capture or analysis failures and quality-flagged ID dwells are tracked separately. Only the confirmed outcome supplies a positive physical-activity label. Emission or reception can change between the two dwells. The sample-counter gap is saved for that reason.

Export a snapshot from completed runs, including incomplete pairs from runs that stopped early. The exporter prefers a replay bound to the exact capture manifest and falls back to the live readout when a replay is absent.

```bash
.venv/bin/python -m tools.export_adaptive_id_pairs --output "$snapshot_path"
```

Set `snapshot_path` to a new JSON filename. Each row includes the preceding edge power, matched-pilot hits and margins, selected channel, and the subsequent ID outcome. `id_dwell_activity_positive` is 1 or unknown. For the practical question “will the next ID dwell decode?”, `next_id_decoded` also permits 0 for a usable dwell where the decoder abstained. Analyze that second target using `eligible_for_decode_prediction`. ID values, selection probabilities, tuning gap and IQ references are under `audit` so the ID outcome cannot leak into edge features. Evaluate an edge-only score against both historical power and matched-pilot baselines. Randomly assign whole passes or independent scan groups to train and test, and compare ID yield at a fixed fraction of selected visits on the balanced cohort. Break out results by channel, edge and measured gap.

## Evidence behind the defaults

In 1,380 historical adaptive scans, the old RX0 energy threshold flagged 17,294 of 1,254,209 visits that passed a matched pilot search on either lane. Its 1.38% recall is the reason to retain a same-channel ID dwell after quiet edge measurements. The reference examines the first 20 ms of a 120 ms dwell. The archive contains no simultaneous ID labels. [Historical detector review](/srv/bulk/leo/research/20261206-adaptive-id-detector/README.md)

In a separate 90-scan sample, the probability of a pilot detection on the next same-channel visit within three seconds was 54.0% following a matched pilot and 32.7% following a pilot miss. A previous energy ACTIVE gave 38.8%, and a previous energy QUIET gave 41.5%. That supports using recent waveform evidence to choose revisits. The new acquisition path's actual revisit time and ID yield require a paired rooftop run. [Next-visit counts](/srv/bulk/leo/research/20261206-adaptive-id-detector/revisits-sample.json)

Offline the new reader recovered conditional low-15 values 2694 and 1133 from two separate 240 ms rooftop windows. Each window was deliberately selected for the most archived preamble detections in its recording. This tests the ID readout when signal is present. The 64-visit edge replay used separate historical RF data. [ID readout and controls](/srv/bulk/leo/research/20261206-adaptive-id-detector/replay-roof-id.json) · [RX0 edge replay](/srv/bulk/leo/research/20261206-adaptive-id-detector/replay-new-edge.json)
