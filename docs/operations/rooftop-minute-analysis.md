# Rooftop 60 MS/s analysis

The station publishes **FULLSAMP05 for every newly analyzed one-second scan**. The 400 ms profile uses FULLSAMP03 and the 200 ms receiver uses FULLSAMP02. Historical reports carry their original decoder, schema and artifact digests.

The channel 2 recorder rotates between the reference IF of 1,342,343,750 Hz with 56 MHz RF bandwidth, the direct XYZ IF of 1,341,810,378 Hz with 56 MHz bandwidth, and the same direct IF with 49.68 MHz bandwidth. Each fixed-frequency acquisition contains 40 science refills and a separate endpoint witness. The station records 60 MS/s complex at 30 dB manual gain. Its capture timer checks the publication backlog before admitting a new triplet. The publisher analyzes the verified science refills and atomically seals reports under `/srv/bulk/leo/rooftop-minute/reports`.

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

## Replaying an archived scan

Run the staged worker with the same science environment and verified host-side profile tools as the station service. Supply a new report directory outside the recording. The analyzer verifies an existing sealed report before reusing it.

```sh
python tools/analyze_minute_burst.py /srv/bulk/leo/rooftop-minute/recordings/RECORDING \
  --station-root /srv/bulk/leo/rooftop-minute --output /path/to/new-report
```

The detail endpoint `/api/v1/minute-bursts/RECORDING` lists the visible plots. For example, `/api/v1/minute-bursts/RECORDING/artifacts/full--fullsamp05-fusion.png` serves the fusion plot. The archive’s `sha256.json` covers the PNGs and machine-readable ledgers.
