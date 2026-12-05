# FULLSAMP07 archived IQ replay

From the repository root, use the station analysis Python environment and an account with read access to the original recording. The output directory must be new.

```sh
PYTHONPATH=src:. OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
  python -m tools.fullsample_benchmark.fullsamp07_iq \
  /srv/bulk/leo/rooftop-minute/recordings/20261205T051710Z-02 \
  /tmp/fullsamp07-051710-02
```

The command independently verifies the native one-second receipt, payload hashes, hardware counters and endpoint witness. It loads the 40 science refills. It reads the actual IF, sample rate and RF bandwidth from the receipt. No network, fleet catalog, satellite identification, published analysis or prior trajectory is required.

1. Search the recorded bandwidth for the PSS and SSS preamble pair. Group compatible starts into frame clocks, then refine each clock with the established fractional and quadratic timing checks. Acquisition uses the common channel-wide SSS. The legacy preamble accessor calls `axis_model("X")[1]`; element 1 is byte-identical for all three coordinate choices. Its axis-specific tone templates do not enter the search. A scan with isolated preamble pairs and no coherent frame clock publishes a manifest with an empty clock list.
2. For each accepted start, require complete, unclipped matched apertures for the actual and displaced placements. Read D24 at the measured CFO with the same bandwidth guard, resource descrambler and phase convention on X, Y and Z. For each reader (joint-129 and SSS-17), measure the target symbol, following symbol and the two time displacements. Both readers apply a bounded, per-placement amplitude weight on every XYZ carrier. Positive values favor a zero bit, negative values favor one. A magnitude is a relative RF weight.
3. Assign the counter to its established random receiver-millisecond fold. Fit XYZ with each fold removed in turn. The draft fitter requires finite values at all 192 indices on both readers and all four placements. The raw arrays preserve every aperture-clean frame, including NaNs for unavailable carriers. A fit for a held frame predicts coordinate words; its matched and qualified counts show how much measured RF evidence corroborates each bit.

The manifest records the source hashes, first and exclusive-end science counters, acquisition counts, axes, readers, placements and artifact hashes. Each `clock-NN.npz` has shape `(frames, 2 readers, 4 placements, 3 axes, 64 bits)` for `soft`. Bit order is LSB 0 through MSB 63. The file also stores eighth-sample counters, CFO, actual control displacements, random fold and time since capture start. Its `clock-NN-fit.json` companion stores the held frame roster, per-fold fitted trajectory and support at each placement/axis/bit. A different tuning changes physical carrier coverage. A shared processing rule does not equalize receive SNR across the band.

Both commands use the one-second production search. They score XY, XZ and YZ proposals jointly and admit the symmetric prefix fallback when all initial pair fits are unavailable. The optional `--prefix-only` flag reproduces the historical draft. The same production fit can be rerun on an exported clock.

```sh
PYTHONPATH=src:. OPENBLAS_NUM_THREADS=1 \
  python -m tools.fullsample_benchmark.fullsamp07 \
  /tmp/fullsamp07-051710-02/clock-01.npz \
  --output /tmp/fullsamp07-051710-02-recheck.json
```
