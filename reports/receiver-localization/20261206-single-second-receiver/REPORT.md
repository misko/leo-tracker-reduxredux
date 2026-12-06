# Where on Earth could one second of Starlink RF place a stationary receiver?

**Keep FULLSAMP07 as the production satellite trajectory estimator.** For locating an unknown receiver, use a satellite fit that omits the station coordinates, retain alternative satellite trajectories, and report a region on Earth. The existing production fit uses station visibility and station-centered search bounds. Reusing it directly would feed the receiver's location into the answer. The separate filter report documents the EKF and PF comparisons and the case for running calibrated bit-confidence estimates alongside FULLSAMP07. [Filter report with figures](../20261206-filter-uncertainty/REPORT.md) · [Receiver-blind refit](blind-state/RESULTS.md)

**The change in relative speed over one second contains location information.** Across 256 simulated receivers, adding this change to the midpoint range rate reduced the median nominal 90% area from **819,000 to 505,000 km²**. The joint regions contained **195 of 256 receivers (76.2%)**. Thus the maps help rank locations, but the unadjusted 90% label substantially overstates their measured coverage. Six strong rooftop examples produced smaller regions and illustrate why the choice of geometry matters. [Numerical distributions](global256/localization-summary.json) · [Per-case results](global256/maps-0.25.csv)

![Distribution of single-second receiver areas across 256 synthetic sites](global256/global-results.png)

## What a change in relative speed measures

With exact measurements there is an analytic inverse on WGS84. Across the 256 simulated sites it returned two visible locations in 246 cases and one in 10. The derivation includes a circular-orbit shortcut and a figure showing the two geographic solutions. [Analytic inverse and noiseless check](analytic/DERIVATION.md)

Take a ground receiver stationary in Earth-centered, Earth-fixed coordinates, with unknown surface position \(r\). At the middle of the second let \(p,v,a\) be the satellite's position, velocity and acceleration in the same rotating frame. Define \(\rho=\|p-r\|\) and \(u=(p-r)/\rho\). Positive range rate means the satellite is receding. Differentiation gives

\[
\dot\rho=u^\mathsf{T}v,\qquad
\ddot\rho=u^\mathsf{T}a+
            \frac{\|v\|^2-(u^\mathsf{T}v)^2}{\rho}.
\]

The first measurement says which component of the satellite's velocity points along the line of sight. Many places on Earth see that same component. The second measurement says how fast the projection itself changes. In particular, transverse motion changes the viewing direction faster when the satellite is closer. Near an overhead pass the range rate can momentarily be zero while its slope is large. A stationary receiver in ECEF already moves with Earth's rotation; inserting its inertial rotational velocity again would count that motion twice. [Historical Doppler-curve geometry, NASA](https://ntrs.nasa.gov/api/citations/19730024376/downloads/19730024376.pdf)

On a surface of assumed height there are two horizontal unknowns. One exact range rate normally leaves a curve. Adding its slope can constrain both local directions where the gradients of the two measurements are independent. Global ambiguity persists. On a spherical, nonrotating Earth with a planar satellite trajectory, two receiver positions reflected across the orbital plane have the same distance, range rate and slope. Earth's rotation, oblateness, and a longer observed arc can break that symmetry. Over one noisy second the two sides can still fit almost equally well. The geometry here assumes a stationary receiver and zero ellipsoid height. Receiver motion would introduce more unknowns. [Historical Doppler mirror geometry, NASA](https://ntrs.nasa.gov/api/citations/1978009187/downloads/1978009187.pdf)

The one-second signal is subtle. An acceleration of 15 m/s² changes range rate by 15 m/s across one second. The midpoint of its propagation-delay curve departs from the straight chord joining its endpoints by only \(|\ddot\rho|T^2/(8c_{\rm light})\), about **6.3 ns**. At 80 m/s² it is about **33 ns**. Estimating fractional arrival time across many preambles helps measure curvature that is small relative to one 60 MS/s sample (16.7 ns). The 256 simulated passes had a median true range acceleration of **15.1 m/s²** and spanned **0.12–101.51 m/s²**. [Orbit and endpoint checks](global256/ORBITS.md)

## What happens when the clock is uncertain?

A useful one-second observation model is \(z_0=\dot\rho+b+\epsilon_0\) and \(z_1=\ddot\rho+d+\epsilon_1\), with \(b\) the apparent rate bias and \(d\) its drift. For a constant but completely unknown \(b\), marginalizing over it removes the absolute-rate constraint. Curvature can still restrict the receiver's location if drift is bounded. If \(b\) and \(d\) are both unrestricted, these two measurements can fit any visible location. Satellite state uncertainty further broadens the inference. Frame timing and carrier offset have different oscillator contributions; several readouts from the same oscillator do not automatically provide several independent geometric measurements. [Rooftop clock evidence](rates/RESULTS.md) · [Doppler positioning measurement model](https://link.springer.com/article/10.1186/s43020-023-00098-2)

For each possible receiver cell we predict these observables, evaluate their joint likelihood and integrate over satellite and clock uncertainty. The prior is uniform per square kilometre of WGS84, including ocean. Geometric visibility supplies a horizon cut. We rank posterior **density per unit area** and sum the surface area of the highest-density cells until they contain the stated model probability. A disconnected region is allowed. A 90% area describes modeled probability mass under the stated assumptions. The separate containment count checks how often it covered the known location.

## Experiment at 256 random Earth locations

We drew 256 receiver sites uniformly by ellipsoid surface area and used 16 historical epochs. For each site we selected one geometrically visible Starlink spacecraft at random. We propagated actual, already-available Space-Track TLEs with SGP4 at the start, midpoint and end of the second. The resulting 254 distinct satellite orbits define simulation truth. To model what the receiver would know, we perturbed the state using paired position and velocity discrepancies from ten earlier receiver-blind RF fits, rotated into the simulated orbit's radial, along-track and cross-track directions. In the inverse model, the corresponding per-component RMS scales were **3.85 km and 4.17 m/s**. A separate test substituted a prior historical catalog. [Forward geometry and source TLEs](global256/ORBITS.md)

The radio noise came from actual paired errors of frame-timing range rate and slope versus orbit geometry at the surveyed roof. The errors incorporate clocks, association, timing and TLE discrepancies. We learned a two-dimensional error distribution from **66 spacecraft** and generated challenges with observed pairs from **66 different spacecraft**. Each pair kept its clock bias, outliers and correlation. Across both groups the median raw rate error was −249 m/s and the median absolute slope error was 4.2 m/s². This is a transfer of one rooftop radio's noise to different geometries. The labeled TLEs supply orbits and a comparison reference; a TLE by itself cannot tell us the noise of a radio. No RF-dependent site-calibration coefficient was fitted. [Measured noise and split](global256/NOISE.md)

| Evidence in a single second | Median nominal 90% area | 10th–90th percentile area | True site inside |
|---|---:|---:|---:|
| Visibility alone | 16.06 million km² | 14.32–16.50 million km² | Uniform footprint has no unique highest-density 90% subset |
| Midpoint rate, historical clock-error distribution | 819,000 km² | 604,000–1,305,000 km² | 219/256 (85.5%) |
| Slope, unconstrained constant rate bias | 9.68 million km² | 3.59–11.24 million km² | 214/256 (83.6%) |
| Rate and slope, historical joint errors | 505,000 km² | 180,000–1,121,000 km² | 195/256 (76.2%) |
| Rate and slope, zero-centered 1 ppm rate-bias prior and empirical slope errors | 933,000 km² | 406,000–1,863,000 km² | 204/256 (79.7%) |
| Rate and slope, historical errors plus 50 m/s² clock-drift uncertainty | 761,000 km² | 570,000–1,276,000 km² | 218/256 (85.2%) |

The joint region was smaller than the rate-only region in **242 of 256** cases. The median paired area reduction factor was **1.52**. At elevations below 10° (150 cases), the median joint area was **547,000 km²**. Above 30° (21 cases) it was **92,000 km²**. The simulator sampled a visible satellite uniformly; many orbits cluster near the horizon. Weighting each location by the exact satellite selection rule, proportional to \(1/N_{\rm visible}\), changed the median joint area to **505,000 km²** after rounding and retained 195/256 coverage. Real beams and antenna gain would select a different distribution. The inverse grid spacing was 0.25°. Halving it on 16 fixed cases changed the computed 90% areas by at most **0.64%**. [Geometry distributions](global256/localization-summary.json) · [Simulation protocol](global256/PROTOCOL.md)

On the **238** cases with an older catalog available, substituting the older state reduced containment from **181/238 to 161/238** under the same noise and assumed state uncertainty. Median paired area changed by less than 0.1%. A sharply drawn map can therefore be displaced by ephemeris error. The older and reference TLE projections differed by a median **15.45 km and 16.44 m/s**. That is a difference between two catalog predictions. [Orbit comparison](global256/ORBITS.md)

### How wide would an empirically checked region be?

As a follow-up after seeing undercoverage, we used one geometry per spacecraft from **33** of the noise donors to choose a probability-mass cutoff, then checked it on the other **33** donors. The calibration required including **99.9968%** of this particular model's mass to target 90% coverage. On all **128 geometries** generated with the reserved donors, containment rose from **93/128 to 122/128 (95.3%)**, while median area rose from **481,000 to 1.74 million km²**. Taking just one reserved geometry per donor gave **32/33** coverage. This is a check on a proposed region-size adjustment in this simulation. Small donor counts, repeated orbits/noise and transfer from one antenna site limit how accurately it can predict geographic coverage in deployment. [Coverage check and exact cutoff](global256/region-check.json)

## Six actual one-second rooftop captures

The satellite refit removed the known roof, its horizon test, its search bounds, and the station-conditioned altitude preference. It used relative frame times, soft XYZ bit measurements and a general low Earth orbit prior. All six clips produced states. Four retained competing satellite positions over 100 km apart. Within-clip state spread can also miss common error, so the maps carry the alternative trajectories and a 5 km/20 m/s per-axis sensitivity floor. The six recordings were previously selected as strong, position-associated cases. The hidden rooftop coordinates enter the map evaluation only after inference. [RF state provenance](blind-state/RESULTS.md)

The timing fits measured apparent range accelerations of **54–112 m/s²**, much larger than the typical random geometric sighting. The frame-timing sign convention was learned from previous passes; it is an explicit transfer assumption. The maps below use the raw apparent rate and a zero-centered Gaussian clock-bias prior of **1 ppm** (about 300 m/s), the fitted midpoint/slope covariance, and a 15 m/s² slope-error floor. An unrestricted constant bias gives the slope-only column. An earlier surveyed-roof absolute-rate correction was excluded. [Timing fits and sign test](rates/RESULTS.md)

| Recording (UTC label) | Apparent rate (m/s) | Apparent slope (m/s²) | Rate-only area | Slope-only area | Joint area |
|---|---:|---:|---:|---:|---:|
| 054107Z-02 | −1,931 | 70.3 | 1,131 | 4,600 | 752 |
| 055955Z-01 | +938 | 83.6 | 1,092 | 973 | 228 |
| 111638Z-02 | −3,293 | 82.1 | 1,637 | 988 | 146 |
| 122647Z-01 | −4,330 | 53.8 | 1,175 | 6,358 | 749 |
| 151721Z-03 | +608 | 88.6 | 885 | 695 | 135 |
| 172554Z-01 | −108 | 112.4 | 893 | 323 | 72 |

Areas in this table are nominal 90% highest-density areas in **thousands of km²**. Each row uses its own second independently. The withheld roof fell inside all six joint regions, whose median area was **187,000 km²**. Raising the clock-drift floor to 50 m/s² expanded the joint median to **1.09 million km²**. Widening the satellite floor to 25 km and 100 m/s instead expanded the original joint median to **241,000 km²**. All six observations came from one roof. Each tests an RF geometry, not a new receiver location. [Per-capture areas and checks](postfit-roof-check.csv) · [All six uncertainty scenarios and comparisons](receiver-areas.png)

![Receiver-location hypotheses for one real one-second recording](receiver-map.png)

## Recommendation

Use FULLSAMP07 for satellite position and velocity on the rooftop pipeline. For receiver localization, retain the receiver-blind refit and publish the joint geographic density, the rate-only and free-offset alternatives, the assumed clock drift, and measured coverage alongside any region. One second is enough to rank large areas and can reject much of the visible footprint on favorable passes. For a receiver fix, the most informative next observation would be a second independently identified satellite with a different line of sight, or a longer arc over which the Doppler shape can be distinguished from clock drift. [Filter decision](../20261206-filter-uncertainty/REPORT.md) · [Global source data](global256/orbits.csv) · [Six archived probability grids](grid-0.25)
