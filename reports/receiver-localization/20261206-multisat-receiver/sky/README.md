# Simulated skies and emitter selection

The study uses the 256 zero-height WGS84 sites from the single-second analysis. Those locations were drawn uniformly in ellipsoid surface area and include oceans. Each site was visited at eight distinct historical epochs chosen from December 4 and 5, 2026 UTC. The sixteen possible start times are three hours apart. Each repeat covers all sixteen start times with sixteen sites per time. All sequences use independently randomized 1, 2, 3, 4 or 5 second gaps between successive clip midpoints. Measurements at 1, 2, 4, 8 and 16 satellites use nested prefixes of each sequence.

Each sequence freezes the latest available Space-Track snapshot in the historical archive before its first science second. Each one-second observation uses a separately evaluated sky. Eligible satellites have numerical Starlink names, TLE epochs in the preceding 72 hours and before the science start, successful SGP4 results at both ends and the midpoint, and approximate geodetic altitude between 225 and 850 km. The receiver's WGS84 normal defines its geometric horizon. Random draws are uniform over geometrically visible satellites at the midpoint after excluding all earlier emitters in the same sequence. A specific roof antenna, beam scheduling, radio visibility, terrain and opportunities to decode are outside this model.

The primary sequence preserves each earlier case's first site, time, emitter, state error donor, selected orbit state and line-of-sight observables. Each additional repeat independently resamples the waiting times, emitters and RF-like state error donors, with start times assigned in a balanced random rotation. The code evaluates SGP4 at the actual half-second knots, then rotates TEME to Earth-fixed position and velocity using the project's Greenwich sidereal-time conversion. Position and velocity are in ECEF meters and meters per second. Positive range rate means increasing receiver–satellite separation.

Each perturbed satellite state resamples a complete six-component orbit-frame residual from ten development recordings of the site-blind FULLSAMP07 fit versus a causal TLE. The residual is rotated into the new satellite's radial, along-track and orbit-normal basis. The median 3D position and velocity perturbations are 5.14 km and 5.48 m/s, with 90th percentiles of 12.63 km and 14.13 m/s. The small development set and TLE discrepancy enter the uncertainty of these simulations. The perturbed acceleration comes from the gravity and rotating-Earth model applied to the perturbed state.

Across 2,048 sequences and 32,768 observations, 10,577 distinct NORAD IDs were selected. Geometrically visible counts ranged from 157 to 609, with median 380. Median selected elevation was 7.36° and median slant range 1,787 km. The median span from first to sixteenth midpoint was 45 s, range 24–61 s. All observed satellite IDs occur in the corresponding saved visibility roster. Every sequence used 16 different IDs. The independent per-event range-rate check agreed to machine precision. [Validation](verification.json)

## Inspect the sky at a location and time

Example for the first original site using the project Python environment, from the artifact directory, with access to the archived catalogs.

```bash
python sky_at.py --lat -10.835289516310693 --lon 169.55160782366363 --utc 2026-12-04T00:00:00Z
```

The example returns 281 named satellites in descending elevation order, with slant range, range rate, TLE epoch and source digest. The saved first roster contains exactly the same 281 NORAD numbers. [Example output](case0-first-sky.csv)

To list the visible NORAD IDs and identify the selected emitter for any study observation, use `python visible_at.py --case 0 --observation 1 --repeat 0`. Cases are numbered 0–255, observations 1–16 and repeats 0–7. Adding `--elements-dir` with a local copy of the original visible-elements tables also returns names and both orbit-element lines.

## Artifacts

- `sequences.npz` contains the primary 256×16 study. Files `sequences-1.npz` through `sequences-7.npz` contain the other epoch schedules. True and perturbed Cartesian vectors add a final dimension of size 3. `time_ns` denotes UTC Unix nanoseconds at the science midpoint.
- `emissions.csv` and its numbered counterparts give each selected satellite, donor, UTC midpoint, site and causal catalog provenance.
- `visibility.npz` and its numbered counterparts list all eligible NORADs for each event. For zero-based case `i` and one-based observation `k`, use index `16*i+k-1` and slice the concatenated `norad` array using two consecutive entries in `offsets`. The corresponding `visible-elements.csv.gz` joins on (catalog digest, NORAD) to recover the name and both TLE lines.
- Reproduction uses `python make_sequences.py --repeat 0` through `--repeat 7`. Persisted membership, geometry, uniqueness and epoch balance are checked by `python check_sequences.py`. [Sequence generator](make_sequences.py) · [Historical sky calculator](sky_at.py) · [Original single-second forward model](../../20261206-single-second-receiver/global256/ORBITS.md)
