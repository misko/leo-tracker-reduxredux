# Rooftop 60 MS/s minute analysis

The station's minute recorder archives three fixed-frequency channel 2 windows per cycle under `/srv/bulk/leo/rooftop-minute/recordings`. The independent `leo-rooftop-minute-publish.timer` drains sealed recordings with `tools/publish_rooftop_minutes.py`. Every new 200 ms analysis calls the same synchronization routine through `tools/analyze_minute_burst.py`.

## Frequency correction and frame timing

On each acquired clock the analyzer randomly assigns all nominal frame opportunities to four balanced folds, using seed 20261130 and the recording name and clock number. For each fold it estimates arrival time and a straight-line received frequency from training frames distributed throughout the window. A held frame and its displaced controls use that fold's frequency at their predicted time. The digital correction has the opposite sign from the received offset. Frame acquisition selects candidate clocks using the recording as a whole, so these held-out measurements evaluate interpolation on an established clock.

The dashed line on the frequency plot is a separate descriptive estimate fitted to all available training preambles after validation. Colored points show predictions for each excluded fold. The existing ID and X payload analyses use the corrected accepted frames and keep their own consistency and control checks.

## WebUI and archive

Open **Minute bursts**, select a published recording, and use **Plot** to switch images. The default image for a report containing it is `random-linear-fits.png`. If acquisition finds no clock, the image explains why a fit is unavailable. The archive retains `overview.png` and the per-clock payload plots. A direct link to a particular recording has the form `/?view=minute-bursts&burst=<recording-id>`.

Each result is sealed before it becomes visible. The detail endpoint at `/api/v1/minute-bursts/<recording-id>` lists the images and their hashes. The PNG and the synchronization ledger are available under `/api/v1/minute-bursts/<recording-id>/artifacts/`. The ledger records the holdout method, the per-fold fits, the full-window estimate, and each target and control measurement. Previously published reports keep their original contents.

To replay an archived recording in a fresh output directory without opening the radio, run the following from the checkout root with the project Python environment active.

```sh
id=20261129T205746Z-03
python tools/analyze_minute_burst.py "/srv/bulk/leo/rooftop-minute/recordings/$id" --output "./replay-$id"
```

The station stages worker dependencies using `deploy/scripts/stage-rooftop-minute`; the runtime file list comes from `tools/analyze_minute_burst.py --runtime-files`. The live publisher starts from `/opt/leo-rooftop-minute/current`. Following a release, check a newly scheduled recording through the HTTP detail endpoint, compare the downloaded image hash with its report, and inspect `synchronization.holdout.method` for `random-frame-linear-v1`.
