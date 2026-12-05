# Original FULLSAMP06 seed search on all three coordinate pairs

This offline experiment accepts one fold's training times in midpoint-relative seconds and a training array of shape `(frames, 3, 64)`. Use the established random receiver-time folds and pass the bounded mean of the two target readers. The existing FULLSAMP07 module validates the physical counter origin, reader dimensions, fold membership and frame eligibility.

```python
from tools.rooftop_burst_replay import fullsamp07, fullsamp07_pairs

states, winner, scores, feasible_counts = fullsamp07_pairs.fit(
    training_seconds, training_xyz, fullsamp07.OFFSETS, fullsamp07.STEPS_M
)
```

The state array contains the XY, XZ and YZ families. For each family the measured pair supplies position/velocity proposals, and WGS84 height and geodetic height-rate hypotheses complete the missing coordinate. The search refines each complete state at seven shell resolutions, then applies the common XYZ fine refinement. Each candidate's final score includes all three RF fields and the original soft orbital prior in physical Earth-fixed coordinates. The return includes the winning family index, or −1 when the search abstains. Each finite state contains position in meters, velocity in meters per second and acceleration in meters per second squared.

The seven-stage search uses the original two measured coordinates first during its final ordered local update. Family scores and final symmetric refinement use equal rules for all three coordinates. Input normalization and the primary/alternate velocity selection used in production are separate algorithm choices. On the archived benchmark, the pair search restored 317 missing predictions and missed 2,517 other predictions. The original-first FULLSAMP06 release remains the one-second default. [Paired evaluation, data and reproduction instructions](/srv/bulk/leo/research/20261205-fullsamp07-pairs/README.md)
