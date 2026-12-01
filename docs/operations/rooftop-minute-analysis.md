# Rooftop 60 MS/s minute analysis

The station's minute recorder archives three 200 ms windows per cycle under `/srv/bulk/leo/rooftop-minute/recordings`. Each window stays on its assigned channel. Spectra use 60 MS/s complex sampling and 56 MHz RF bandwidth. The scheduler waits 60 seconds after a triplet completes. The independent `leo-rooftop-minute-publish.timer` drains sealed recordings with `tools/publish_rooftop_minutes.py`.

## Balanced channel and gain comparison

Each group of eight consecutive window assignments contains every combination of channels 1 through 4 and the two gain settings. A campaign seed and block number determine a fresh random order. Blocks cross triplet boundaries. The plan ID and slot ordinal persist across service restarts, and a retry uses its original assignment. A failed or skipped assignment counts toward the plan. Verified exposure can therefore differ from scheduled exposure.

| Starlink channel | Nominal receiver ID-tuned IF (MHz) |
|---|---:|
| 1 | 1078.046875 |
| 2 | 1328.046875 |
| 3 | 1578.046875 |
| 4 | 1828.046875 |

The WebUI shows the planned channel and gain while capture is pending, and the verified receiver settings once the receipt is available. Manual gain is 30 dB. The other setting is slow-attack AGC.

The first-day comparison uses the 24 hours starting at the first scheduled window of the plan. `tools/review_rooftop_minute_campaign.py` reads the minute API and reports scheduled, verified and analyzed exposure and ID and X-bit yields for all eight cells. Pass the plan ID, start time in Unix nanoseconds and an output Markdown path. The review leaves collection running.

## Frequency correction and frame timing

On each acquired clock the analyzer randomly assigns all nominal frame opportunities to four balanced folds, using seed 20261130 and the recording name and clock number. For each fold it estimates arrival time and a straight-line received frequency from training frames distributed throughout the window. A held frame and its displaced controls use that fold's frequency at their predicted time. The digital correction has the opposite sign from the received offset. Frame acquisition selects candidate clocks using the recording as a whole, so these held-out measurements evaluate interpolation on an established clock.

The dashed line on the frequency plot is a separate descriptive estimate fitted to all available training preambles after validation. Colored points show predictions for each excluded fold. The existing ID and X payload analyses use the corrected accepted frames and keep their own consistency and control checks.

## FULLSAMP01 all-64 position and velocity fit

FULLSAMP01 uses reproducible random splits of whole frames within each 200 ms recording. Each frame's bit measurements and displaced controls stay together. Timestamps still determine elapsed time for fitting position and frequency. The group assignments determine which measurements a fit can use and which ones score its predictions. The velocity index and clock ledgers carry `algorithm_name: FULLSAMP01` alongside the existing method identifier `all64-velocity-prior-v1`.

The per-clock ID ledger records how frames were assigned for independent ID reads. The stable-sign ledger (`stable-x-random.json`) records the eligible slots, seeds and fold assignments. A stable X sign must agree across all three random partitions and beat the displaced controls on every held fold. A separate noise check flips nearby frames together to account for shared disturbances. These checks measure repeatability within the recording.

Every new verified 60 MS/s minute window publishes a velocity-prior index. Each clock with at least 24 usable frames covering both position fields gets an X and a Y fit. Both use the same 17-carrier measurements and frame assignments as the upper-27 comparison below. Bit 63 is the MSB and bit 0 is the LSB. Coarse position bits anchor the midpoint. The velocity search weights fraction bits by their cell width, expected motion over the burst and spatial search resolution. A frozen global historical prior supplies component speeds within ±8 km/s. Its date range and source hashes are in the index.

The default plot shows agreement with the held RF signs and marks supported and changing positions across three randomized four-fold splits. The velocity plot shows the twelve fitted slopes and the two comparison estimates. The reported speed is the median of the four primary slopes. The exploratory quality flag checks the range of all twelve slopes (≤1,000 m/s), agreement with a second local refinement (≤250 m/s), and positive held evidence over both zero and reversed motion. Supported bits and slopes can be available even when a complete coordinate word is unresolved. Z is outside the scope of this fit.

Open **Minute bursts**, select a scan, and use **Plot** to switch between bit agreement and velocity. **Analysis files** links to `velocity-prior.json` and the per-clock `clock-NN-velocity-prior.json`, including fold assignments, per-bit evidence, per-frame signed observations, held predictions and stricter agreement between fit methods. Every scan publishes both plot types, with the acquisition or coverage reason shown when a fit is unavailable. The two aggregate study figures are linked under **Reference plots from the 12-hour rooftop study**.

## Upper-27 random-frame X and Y comparison

For each acquired frame clock, the decoder compares a fixed Earth-centered, Earth-fixed coordinate with a coordinate moving at constant velocity during the 200 ms window. It fits X and Y separately from the measured phase evidence. Each eligible frame belongs to one of four balanced random sets. For each set the decoder fits on the other three and scores predictions against the frame measurements in the excluded set. The fit uses bits 63–37. Bits 36–29 show how the model predicts positions below the fitted range. The same frames and four signal placements are used for the fixed, moving, and independent constant-bit predictors.

The per-clock statistics give midpoint coordinates in metres, velocity components in metres per second, held-out sign agreement, and counts of supported and changing bit positions. The midpoint and velocity use all eligible frames. A position qualifies when the target's mean signed agreement is positive and exceeds all three displaced controls in each held-out fold. A changing bit also needs evidence for both predicted values. Two additional random partitions test how sensitive the result is to the frame assignment. Sign agreement measures how well a model predicts noisy RF observations. These fits can support individual position bits without yielding a validated spacecraft position.

## WebUI and archive

Open **Minute bursts** and select a published recording to inspect its X/Y motion results. Use **Plot** to see held-out agreement by bit, frame synchronization, or the frequency fit. The motion result explains when a window has no frame clock or a clock has too few eligible observations. A direct link to a recording has the form `/?view=minute-bursts&burst=<recording-id>`.

Each result is sealed before it becomes visible. The detail endpoint at `/api/v1/minute-bursts/<recording-id>` lists the images and their hashes. The PNG and the synchronization ledger are available under `/api/v1/minute-bursts/<recording-id>/artifacts/`. The ledger records the holdout method, the per-fold fits, the full-window estimate, and each target and control measurement. Previously published reports keep their original contents.

To replay an archived recording in a fresh output directory without opening the radio, run the following from the checkout root with the project Python environment active.

```sh
id=20261129T205746Z-03
python tools/analyze_minute_burst.py "/srv/bulk/leo/rooftop-minute/recordings/$id" --output "./replay-$id"
```

The station stages worker dependencies using `deploy/scripts/stage-rooftop-minute`; the runtime file list comes from `tools/analyze_minute_burst.py --runtime-files`. The live publisher starts from `/opt/leo-rooftop-minute/current`. Following a release, check a newly scheduled recording through the HTTP detail endpoint, compare the downloaded image hash with its report, and inspect `synchronization.holdout.method` for `random-frame-linear-v1`.
