# Rooftop 60 MS/s analysis

The station publishes **FULLSAMP07 for newly analyzed one-second scans**. It searches velocity on XY, XZ and YZ, then scores each complete trajectory against all three axes and a soft orbital prior. If none of the three initial pair fits is feasible, a symmetric coordinate-prefix fit can supply the trajectory or initialize a velocity alternative. Each prediction uses the other three random receiver-time folds for training. The 400 ms profile uses FULLSAMP03 and the 200 ms receiver uses FULLSAMP02. Historical reports carry their original decoder, schema and artifact digests.

In the scan detail, the FULLSAMP07 selection plot shows which trajectory source supplied the predictions. The machine-readable ledger at `full/fullsamp07.json` records the per-fold source, candidate scores, gate decisions, midpoint position and velocity, held receiver rows and per-bit agreement with the two RF readers. A predicted XYZ position is a conditional fit. The field decoder separately tests for a complete on-air XYZ word. Historical FULLSAMP06 reports carry their own fallback diagnostics. [Search and selection](fullsamp07-alternate-velocity.md) · [Archived IQ replay](../../tools/fullsample_benchmark/FULLSAMP07-IQ.md) · [FULLSAMP06 replay guide](fullsamp06-shadow.md)

The channel 2 recorder rotates between the reference IF of 1,342,343,750 Hz with 56 MHz RF bandwidth, the direct XYZ IF of 1,341,810,378 Hz with 56 MHz bandwidth, and the same direct IF with 49.68 MHz bandwidth. Each fixed-frequency acquisition contains 40 science refills and a separate endpoint witness. The station records 60 MS/s complex at 30 dB manual gain. Its capture timer checks the publication backlog before admitting a new triplet. The publisher analyzes the verified science refills and atomically seals reports under `/srv/bulk/leo/rooftop-minute/reports`.

The station targets one triplet every 45 seconds, measured from the start of the previous triplet. Each triplet visits all three tunings. The publisher has ten workers. The recorder reserves room for all three windows before starting and defers when they would take the total above ten unpublished windows. Waiting work aged five minutes, or a window still running fifteen minutes after capture, also defers a triplet. After a deferral the timer rechecks in ten seconds. A restart honors the previous triplet’s recorded deadline.

The live admission decision and queue ages are in `/srv/bulk/leo/rooftop-minute/pacing.json`. For the delivered capture rate, count verified windows in `states/` by their first arm time (`before_arm_utc_ns`). Timer activations also include queue checks.

## Reading a result

Open **Minute bursts**, select a one-second scan and open its **Capture diagnostics**. For each acquired clock, the detail gives FULLSAMP04 baseline readings, additional predicted X/Y/Z signs, their combined count and the strict subset of additions. A reading counts one bit index on one frame. The retained motion-fit and direct-word fields have independent qualifications. A complete direct XYZ requires record-marker and per-axis checks.

| Per-scan PNG | What to look for |
| --- | --- |
| Window fusion | Counts of added upper position signs on bits 63–48 (MSB 63), strict short/long-window agreement and control placements. |
| Motion | Experimental evidence for pairs of changing signs under a trajectory fitted on random training folds. |
| Window length and overlap | Experimental all-bit fits at 300 and 400 ms with 75% overlap. |
| Overlapping clocks | Time overlap between observed clocks and geometric opportunity for preamble interference. |
| Record layout and passband | Which nominal D24 and D40 carriers fit inside the guarded aperture at the observed carrier offsets. |
| Frame-start assignment | Previously unused blind starts that meet a clock’s timing and frequency criteria, with wrong-lag controls. |

The fusion step fills missing upper coordinate signs on each clock separately. The random frame fold is keyed to the recording and physical receiver millisecond. The signed masks, fold assignments and placement counts are in `full/fullsamp05.json`. The five experimental and diagnostic views are independent of the primary decision. The source and geometry measurements are in `full/fullsamp05-diagnostics.json`. Every scan has all six PNGs, including explicit empty results when no clock passes acquisition.

The matched release evaluation covered 936 one-second recordings on FS04. Its candidate scorecard counts additional frame–bit readings by axis, clock and recording and includes the comparison on known coordinates. [FS04 scorecard](../../web/public/reports/fullsamp-fs04/candidate-scorecard.csv) · [FS04 distributions](../../web/public/reports/fullsamp-fs04/distributions.png) · [FS04 gain by bit](../../web/public/reports/fullsamp-fs04/gains-by-bit.png)

### Tracking XYZ byte offsets

The scan detail shows the decoder’s nominal D24 address alongside the evidence from individual frame slots on each clock. Byte zero is the start of the first Code 5 directory. For a directory of D bytes, X starts at byte D+7, Y at D+15 and Z at D+23, each at bit 4 with bits numbered from zero. Each coordinate occupies 64 bits. For example, D24 gives start bytes 31, 39 and 47; D40 gives 47, 55 and 63.

The direct-record table counts frames passing the record-marker gate for a unique directory. A separate table counts conditional alternate addresses. It nominates a directory on one carrier parity and checks known marker signs on the other parity, using both native phase readers and three control placements. Frames with conflicting parity assignments abstain. Counts are per clock and frame slot. An unresolved frame has unknown directory length; a zero-byte shift requires evidence for D24.

The alternate-address test evaluates frames with a complete nominal XYZ carrier aperture and enough observations across four random folds. Its candidate lengths are D20, D32, D36 and D40. D20’s held marker sites fall outside the nominal XYZ carriers used by this test. D24 is the reference. The field estimates continue to use D24. New scans include `full/xyz-offset-witnesses.json`, which records eligibility, physical counters, parity, matching sign counts and control outcomes. Earlier FULLSAMP05 scans expose the direct-marker evidence already in their seals.

### Reading alternate-address evidence

The **Alternate XYZ** diagnostics follow clock slots through timing acquisition, payload aperture, directory testing, independent marker agreement and X/Y fills. A fill is one previously blank bit on one frame. A bit already seen elsewhere on the same clock can add a reading. The summary separately counts bit indices first observed on a clock and those that gained fills in two or more random receiver folds.

The reference stream uses D24. For each supported alternate, one carrier parity nominates the directory and the other checks its markers. Only that second parity contributes fills. Two incompatible directory claims on the same frame withhold fills. The partial-aperture experiment can use a complete X field when some Y carriers lie outside the guard. Its count includes the standard fills, and the plot shows the increment. Z remains available for diagnostic comparisons.

Download `full/xyz-decision-audit.json` for scan totals and the list of per-clock files. In each clock file, join `opportunities`, `address.frames`, `measurements.frames` and `payload.frames` by slot within that recording and clock. Physical counters are expressed in eighths of one ADC sample. Each field mask uses bit 0 for the LSB and bit 63 for the MSB. A signed pair contains the supported-bit mask and the subset favoring one. A blank mask and a supported zero have different meanings.

The clock files retain rejected directory hypotheses, wrong-placement scores, modeled carrier coverage, signs allowed by the motion and periodic fits, and observed gains, conflicts and hypothetical losses. Signed projections from both phase readers and four placements are saved for every witnessed slot and a deterministic sample of up to four rejected and four ordinary slots on each clock. The per-slot SINR proxy compares the preamble projection with two displaced-time controls. It is undefined when the target has no excess projection. The displaced measurements and random folds let later replays test a proposed change against the same data.

## Replaying an archived scan

Run the staged worker with the same science environment and verified host-side profile tools as the station service. Supply a new report directory outside the recording. The analyzer verifies an existing sealed report before reusing it.

```sh
python tools/analyze_minute_burst.py /srv/bulk/leo/rooftop-minute/recordings/RECORDING \
  --station-root /srv/bulk/leo/rooftop-minute --output /path/to/new-report
```

The detail endpoint `/api/v1/minute-bursts/RECORDING` lists the visible plots. For example, `/api/v1/minute-bursts/RECORDING/artifacts/full--fullsamp05-fusion.png` serves the fusion plot. The archive’s `sha256.json` covers the PNGs and machine-readable ledgers.

### Satellite ground tracks

Open **Satellite ground tracks** on a FULLSAMP05 scan for the original pre-arm TLE, predicted WGS84 coordinates at the start, midpoint and end of the science interval, and two full-resolution PNGs per associated clock. The global plot spans one orbital period. The local map fits the full one-second paths with a margin around both. Its scale in kilometres changes with the recording. The panel identifies whether a decoded ID confirmed the satellite or the measured X/Y position selected a candidate. A clock without a qualifying association shows its reason.

The fitted X and Y are rotating Earth-centered coordinates derived from received bits with fleet motion and geometry priors. The mapped RF trajectory completes those coordinates with the candidate TLE’s altitude and hemisphere. The two elevation series show the angle above the local WGS84 horizon from the TLE trajectory and from the combined RF X/Y and TLE-derived Z trajectory. The station revision records the rooftop latitude and longitude but omits its height, so the figures label the assumed observer height of 0 m above the ellipsoid. Inferring elevation independently from the decoded position requires a qualified third coordinate.

The spread of the twelve random-fold midpoint fits describes sensitivity to the choice of frames. The UTC bounds describe how far along the orbit the satellite could move within the clock-time uncertainty. Where enough pre-capture historical element comparisons exist, the context inset shows the historical 95th-percentile TLE disagreement radius over the plausible science interval. The radius describes differences between forecasts and subsequent orbital elements. Absolute position accuracy requires independent validation.

New reports seal the `full/ground-tracks.json` manifest and each clock’s JSON and PNGs with the other artifacts. To populate older sealed FULLSAMP05 reports, run `tools/backfill_rooftop_ground_tracks.py` with the station Python environment. An optional list of recording IDs restricts the run. The historical outputs live under `reports/.ground-tracks-v1`; their manifest binds them to the original report digest.

### Line-of-sight measurements

Every full one-second FULLSAMP05 view publishes four PNGs covering received carrier offset and calibrated radial velocity, acceleration during the burst, velocity change since a previous sighting, and disagreement among methods. Positive velocity denotes increasing distance from the roof. Each clock retains separate estimates from preamble frequency, cyclic-prefix phase and frame timing. The empirical timing estimate reverses the sign of the observed frame stretch. The raw apparent rate is also available. Clock counts, midpoint coverage, acquisition-time uncertainty and catalog-association status travel with each result.

For velocity change, match the closest earlier sighting of the same candidate within 15 seconds. Compute differences on each supported measurement using each recording’s actual sky frequency. Three available estimates yield their median. A supported preamble supplies the fallback. Within-burst acceleration comes from frequency slope or frame-arrival curvature, in m/s². Absolute carrier velocity requires an earlier calibration from a different spacecraft in a different triplet within 15 minutes. The timing calibration uses earlier independently identified recordings from the same station. The JSON includes donor and TLE provenance. A missing measurement has an explicit status in JSON and an empty numeric cell in CSV.

Open the motion panel of a scan to view its full-resolution plots or download `full/los-metrics.json` and `full/los-metrics.csv`. The history-page CSV combines up to 100 requested scans through `/api/v1/minute-bursts/los-trends.csv?burst=RECORDING&burst=ANOTHER`. Each acquired clock produces a row; a recording without a clock produces one status row with its observation epoch where available.

When an earlier scan is still processing, the initial metrics identify pending history. The publication worker completes the comparison once the inputs become available and atomically publishes a supplement bound to the parent seal under `reports/.los-metrics-v1`. To populate a specific older FULLSAMP05 scan from its existing sealed diagnostics, run `python -m tools.backfill_rooftop_los RECORDING` with the station Python runtime.
