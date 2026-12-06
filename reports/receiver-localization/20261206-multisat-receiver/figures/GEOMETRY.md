# How much does the sky geometry vary around Earth?

On a 5° global grid, going from one to 16 distinct geometric emitters reduced the median local 90% uncertainty radius from **1,148 km to 99 km**. Across the middle 80% of Earth's surface, the 16-emitter value ranged from 94 to 104 km. These sizes describe the curvature of the likelihood around the true mode. The full surface inversion in the main report measures actual receiver position error, including distant alternatives.

| Distinct emitters | Worldwide median radius | 10th–90th percentile across Earth | Geographic rank agreement between alternating epochs |
|---:|---:|---:|---:|
| 1 | 1,148 km | 1,101–1,218 km | 0.30 |
| 2 | 475 km | 457–495 km | 0.25 |
| 4 | 256 km | 246–265 km | 0.46 |
| 8 | 155 km | 146–161 km | 0.74 |
| 16 | 99 km | 94–104 km | 0.80 |

![Relative difference in local ellipse radius across each 5-degree cell, for one, two, four, eight and sixteen satellites](world-geometry.png)

Every cell has 768 randomized trials. Each samples a different set and order of geometrically visible satellites from the archived sky. The colors compare each location with the global median for the same observation count. At 16 observations the typical simulated geometry was less informative near absolute latitudes 60°–70° (106 km median) than at 40°–50° (94 km) and 80°–90° (92 km). Individual longitudes also vary with the particular epochs and random draws. Geographic rankings from two disjoint sets of eight epochs agreed least for one or two observations. The study assumes uniform selection among all visible eligible satellites. A serving beam schedule or an antenna elevation mask could change the pattern substantially.

The global inversion produced eight actual error measurements per site and observation count. At 16 observations, across the 256 sites the median site error was 49 km and the middle 80% ran from 31 to 73 km. At this N the rank correlation between measured per-site median error and the interpolated local geometry score was effectively zero (Spearman −0.0004). The repeated geometry experiment shows where the likelihood has greater or smaller *local sensitivity*. The eight-sequence test does not establish that those locations can be ranked by actual receiver error. [Site-by-site data](by-site.csv) · [Empirical error map](world-observed-errors.png)

## Computation

1. The grid has 2,592 WGS84 receivers at cell centers from −87.5° to 87.5° latitude. Each receives its own geometric horizon and set of visible Starlink satellites from each of 16 historical SGP4 catalog epochs. We sample 48 random distinct-satellite orderings in each cell and epoch. The five prefixes share each ordering and its random 1–5 s intervals. Global percentiles use cosine-of-latitude cell weights.
2. For receiver surface position $r$, satellite position $p$, velocity $v$ and acceleration $a$ in Earth-fixed coordinates, write $d=|p-r|$, $u=(p-r)/d$, $g=u\cdot v$, and $w=v-gu$. A fixed receiver sees range rate $g$ and acceleration $h=u\cdot a + w\cdot w/d$. Their receiver-position gradients are

   $$
   \nabla_r g = -w/d,\qquad
   \nabla_r h = -(a-u(u\cdot a))/d + (2gw+u(w\cdot w))/d^2 .
   $$

   Our one-meter central-difference check agreed with the expressions to within $1.5\times10^{-12}$ in their respective units. The derivatives project onto the east and north tangent vectors. Unknown common rate bias and drift have Gaussian prior standard deviations of 299.79 m/s and 5 m/s². The observations include clock terms $b+t\dot b$ and $\dot b$.
3. We add the paired timing-error covariance from 66 calibration spacecraft to the pooled projected covariance of 256 state perturbations generated from earlier development scans. For each prefix, the four-parameter normal matrix accumulates the two observations per emitter and clock priors. The Schur complement eliminates bias and drift. If $I$ is the resulting 2D position information matrix, the 90% ellipse has area $\pi\chi^2_{2,0.9}/\sqrt{\det I}$. Its equal-area circle has radius $\sqrt{\chi^2_{2,0.9}}/(\det I)^{1/4}$. This is a local Gaussian uncertainty calculation.
4. For the dense grid the epoch's geometry stays fixed while the clock accumulates the sampled inter-observation intervals. We tested this approximation separately on all 2,048 actual evolving satellite sequences, recomputing each receiver gradient at the true observation times. The corresponding N=16 median local radius was 98.8 km. For individual sequences, freezing orbit states at the start changed the local radius by −11% to +13% across the middle 80%, with median +0.4%. Across the 32,768 emission events, 4.1% of the chosen satellites rose above the receiver's geometric horizon after sequence start. The primary nonlinear simulation computes visibility at every observation.

The ellipse calculation assumes a working Gaussian approximation to the empirical noise, a stationary ground receiver, known associations and local identifiability. It does not predict whether a particular receiver can hear or identify 16 different emissions within the simulated cadence. [Numeric results](world-geometry.json) · [Approximation checks](geometry-check.json) · [Gridded values](world-geometry.npz) · [Reproduction script](world_geometry.py)
