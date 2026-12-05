# FULLSAMP07 offline draft

This historical draft fits Earth-fixed X, Y and Z from the three D24 binary64 coordinate fields in a verified one-second capture. The released FULLSAMP07 uses this symmetric prefix search as a fallback. [Production selection](fullsamp07-alternate-velocity.md)

## Running a recording

From the repository root, use the station Python environment and a new output directory. The raw replay guide includes a real capture path and the expected files. [Raw IQ replay guide](../../tools/fullsample_benchmark/FULLSAMP07-IQ.md)

```bash
PYTHONPATH=src:. python -m tools.fullsample_benchmark.fullsamp07_iq "$recording" "$output" --prefix-only
```

The raw entry checks the science interval and endpoint witness, acquires RF clocks from their preambles, and saves both bounded readers and a JSON fit for each acquired clock. A search with no acquired clocks produces a recording manifest with an empty clock list.

To repeat a fit from one of the resulting clock archives, run the following command.

```bash
PYTHONPATH=src:. python -m tools.fullsample_benchmark.fullsamp07 "$output/clock-01.npz" --output "$replay" --prefix-only
```

An older native clock requires its matching all-placement bounded secondary-reader archive, supplied with `--bounded-reader`. A captured frame, both reader outputs, and all physical controls share a single randomly assigned receiver-time fold. Each prediction is made with that fold withheld. Outputs contain the conditional state per fold and matched and qualified totals per placement, axis and bit. Each position uses meters in ECEF at the midpoint, velocity uses meters/second, and acceleration uses meters/second².

## Search and interpretation

Each axis gets the same prefix, position and velocity search budget. Candidate states combine all coordinates, give each axis a turn as the missing shell component, and use the same orbital checks and soft prior. All three coordinates use the same guarded RF and displaced-control tests. The site position, Earth rotation axis, ellipsoid, instantaneous coordinate exponent, and actual RF carriers retain their physical meanings. The search can abstain when all joint candidates fail visibility or orbital bounds.

In the frozen 672-recording study, both algorithms predicted on 196,492 of the same clock-frame observations across 662 recordings. FULLSAMP07 reduced held-sign agreement by 0.90 percentage points for X and 0.51 for Y. It gained 0.20 points for Z overall, with an inconclusive result on the later cohort. FULLSAMP06 supplied another 317 frame predictions. A conditional position or individual matching sign does not verify a complete coordinate word.

The study archive contains the preregistered roster, per-fold states, per-bit gains and losses, a search-stage analysis, and a separate post-fit comparison against candidate causal orbits. [Study report](/srv/bulk/leo/research/20261205-fullsamp07-draft/REPORT.md)
