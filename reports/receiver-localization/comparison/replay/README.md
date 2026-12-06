# Fixed ALGO08v3 replay with the same 50 km search width

On **DS30-0016**, the installed ALGO08v3 placed the physical receiver **1.644 km** from its station reference with frequency calibration fixed at zero and **1.661 km** away with fitted calibration. The 25 × 25 km and 50 × 50 km regional offers produced exactly the same two positions, assigned the same observations, and published eight figures each. Their center was already 8.193 km from the station. We also replayed the standard withheld control, **DS30-0107**. Both widths withheld that recording.

| Physical recording | Region width | Delivery span | Valid windows / received | GLRT points | Assigned points / tracks / spacecraft | Position error, fixed / fitted | Terminal frequency RMS, fixed / fitted | Raw launcher elapsed |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| DS30-0016 | 25 km | 35.74 s | 713 / 808 | 440 | 109 / 3 / 2 | 1.644 / 1.661 km | 109.375 / 109.479 Hz | 21.24 s |
| DS30-0016 | 50 km | 35.74 s | 713 / 808 | 440 | 109 / 3 / 2 | 1.644 / 1.661 km | 109.375 / 109.479 Hz | 13.85 s |
| DS30-0107 | 25 km | 1.38 s | 27 / 29 | 0 | — | Withheld | — | 2.55 s |
| DS30-0107 | 50 km | 1.38 s | 27 / 29 | 0 | — | Withheld | — | 2.15 s |

These are existing development examples chosen to include one known fix and one known withdrawal. The latter had no detected GLRT points and reported `no_active_curvature`. Use the full DS30 corpus to estimate success rates. Each pair used the same original 10 MS/s I/Q, 20 ms probe settings, causal archive, operator center and screening center. The published square's `width_km` is its full side length. Both positive result grids confirm the requested widths. The decoded detector packets were byte-identical within each pair. The first run always used the 25 km width on one low-priority core, so these times include cache and run-order effects. [Positive receipt](replay.json) · [Withheld receipt](withheld.json)

Receiver accuracy and frequency fit were measured separately. Fitting the coefficient here increased terminal RF RMS by 0.104 Hz and position error by 0.018 km. On the assigned observations, the separately reported residual RMS **decreased** from 106.837 to 106.555 Hz. Both arms shared the same 109 assigned measurements and the same owner digest.

## Same geographic site, epoch and nominal search square

We also simulated FULLSAMP07-like observations at the surveyed DS30-0016 site, starting at its first recorded delivery clock on November 13, 2026 at 11:21:52 UTC. This used the same frozen Space-Track archive and 50 km operator center. At the first midpoint 483 eligible Starlink satellites were above the geometric horizon. For each of 128 draws, we selected sixteen distinct visible emitters at 1–5 s midpoint spacings, perturbed each state using the preceding receiver study's orbit-error donor library, added paired empirical range-rate and acceleration errors and a shared clock, and ran the bounded Student posterior mean. These synthetic signals were generated independently of the physical I/Q. The actual ALGO08v3 recording obtained 109 usable factors from two assigned spacecraft, while each simulated visit supplied one rate and acceleration pair from a different spacecraft.

| Synthetic distinct emitters | Median elapsed span | Median position error | 90th-percentile error | Within 10 km | Closer than already-known center |
|---:|---:|---:|---:|---:|---:|
| 1 | 0 s | 8.28 km | 10.67 km | 107 / 128 | 58 / 128 |
| 2 | 3 s | 8.15 km | 12.61 km | 95 / 128 | 65 / 128 |
| 4 | 9 s | 7.94 km | 14.01 km | 86 / 128 | 68 / 128 |
| 8 | 21 s | 8.43 km | 16.66 km | 76 / 128 | 60 / 128 |
| 16 | 46 s | 10.02 km | 17.88 km | 63 / 128 | 48 / 128 |

At this particular station the search center was unusually informative. For the sixteen-observation prefixes, fewer than half of the realizations improved on the center. In the full 256-site study, true receiver offsets were uniform in the box and the center had 20.0 km median error. The site-specific result illustrates the effect of conditioning on one actual center offset. Only orbital elements available before the first clip were used. The synthetic errors and likelihood calibration come from later December rooftop captures, so this is a retrospective sensitivity analysis. Scoring reproduces DS30's mean-radius great-circle convention for physical fixes and the wideband study's ellipsoidal geodesic for the simulated ones. Here the two center scores differ by 0.96 m. [Synthetic metrics and archive digest](same-sky.json) · [Source](same_sky.py)

## Reproduction

On the Gauss host use the frozen launcher, original recording, historical local TLE archive and production offer. The archive for each case is under `/srv/bulk/leo-dev/ds30-full-20261121/snapshot/inputs/CASE/tle`. The operator offer is `/opt/leo-algo08/current/station/region.json`. Each run requires its own new private output directory. The executable validates the complete frozen release specification before acquisition. The scorer reads operator reference coordinates from the pinned historical audit after exit. The numeric receipts omit coordinates and captured I/Q.

```sh
nice -n 15 ionice -c2 -n7 taskset -c 2 python3 replay.py \
  --launcher /opt/leo-algo08/algo08v3/run --recording "$RECORDING" \
  --archive "$ARCHIVE" --region /opt/leo-algo08/current/station/region.json --output "$RUNS"
python3 summarize.py --runs "$RUNS" --repo "$TRACKER_REPO" --case "$CASE" --output "$RECEIPT"
```

For the DS30-0016 simulation, use the landmark archive for the physical replay and the previously built Student kernels and donor files. The start midpoint is fixed across draws. Only the first 128 rows of repeat-zero noise donors are used. The geometry and state-donor RNG seed is 202612060016. Coordinates stay local throughout this comparison.

```sh
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 nice -n 15 taskset -c 2 python same_sky.py \
  --study "$MULTISAT_STUDY" --repo "$TRACKER_REPO" --archive "$ARCHIVE" \
  --region "$RUNS/w50.json" --replay-json replay.json --output same-sky.json
```
