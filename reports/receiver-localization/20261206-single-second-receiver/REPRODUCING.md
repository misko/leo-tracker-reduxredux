# Reproducing the single-second receiver study

The [single-second results](REPORT.md) and [analytic derivation](analytic/DERIVATION.md) use archived FULLSAMP07 satellite-state hypotheses and two frame-timing observables. The [256-site protocol](global256/PROTOCOL.md) describes the synthetic cases. The measured inputs used by the later multi-satellite experiment are the [paired orbit-state errors](global256/development-state-errors-rtn.csv), [frame-timing residuals](global256/noise-per-spacecraft.csv) and [candidate trajectories](blind-state/development/candidates.csv).

From this directory, a Python environment with NumPy and SciPy can run the geometry and archived-state checks.

```sh
python check_geometry.py
python analytic/solve.py
python analytic/uncertainty/math/verify.py
```

The first command checks both range derivatives and all twelve Cartesian state sensitivities against finite differences. The second computes the exact visible roots from the released 256 synthetic cases and records its checks in `analytic/verification.json`. The third checks differential geometry, conversion of satellite errors into perturbed observations and uncertainty transport. The synthetic sites, recorded outputs and data needed for these checks are included.

To evaluate a real station against the saved probability maps, supply its surveyed WGS84 latitude and longitude in degrees to `score_receiver.py --latitude LAT --longitude LON`. The same two options supply the truth marker when rendering `plot.py`. The receiver solver runs before scoring. The original maps and figures retain the previously published experiment's post-fit comparison. Plotting requires Matplotlib and the station geography asset.

## Rebuilding station inputs

The five nearby dated source directories contain the orbit filters, within-second estimators, matched comparisons, parameter sweep, and uncertainty studies. Their protocols identify the local arrays and commands each replay uses. Some original entry points read earlier station archives by their sibling directory names. To rerun them from the raw facility records, use a scratch directory with the dated studies and the corresponding dated archives in the same parent. The archived studies originally lived under `/srv/bulk/leo/research`.

The reader that rebuilds satellite hypotheses from per-carrier likelihoods uses five repository modules which were checked byte-for-byte against the December 5 source snapshot `20261205-fullsamp07-alternate/source`. The same check covered the three sky geometry, propagation and sampling modules. Other data provenance includes `20261205-fullsamp07-causal`, `20261205-fullsamp07-tle-age`, `20261205-radial-velocity-accuracy` and `20261205-joint-xyz-ablation`. The simulator uses the archived Space-Track catalog identified by the hash in each source-ledger row, SGP4, and the project's terrestrial-frame transformation. The public [source ledger](global256/orbit-sources.csv) includes the element epochs, object IDs, catalog location and digests. The original element lines can be obtained from an authorized copy of the referenced snapshot. The saved propagated states in `global256/orbits.npz` support the downstream experiment independently of access to those catalogs.

On the station, full per-clock reports live under `/srv/bulk/leo/rooftop-minute/reports/<recording>/full/fullsamp07.json`. The FULLSAMP07 station release used commit `235867674c643113921ddf0fee322d9e83679956`. [Production solver](../../../tools/rooftop_burst_replay/fullsamp07_production.py) · [Fold reporting](../../../tools/rooftop_burst_replay/fullsamp07.py) · [RF-reader input specification](blind-state/INPUTS.md) · [Archived filter comparison](../20261206-filter-uncertainty/REPORT.md)
