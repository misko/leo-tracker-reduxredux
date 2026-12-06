# Locating a receiver from one second of satellite RF

**Analytic solution and uncertainty from FULLSAMP07**

One satellite's range rate and its slope usually give two possible receiver locations, even with perfect measurements. On six rooftop recordings, retaining the alternative trajectories supported by the RF increased the median nominal 90% receiver area from **153,000 to 184,000 km²**. Allowing the correlated state errors observed on ten separate development recordings increased it to **187,000 km²**. The larger uncertainty was how much of the apparent rate change should be attributed to clock drift. This report derives the exact intersections, propagates errors around each intersection, and integrates the alternatives over Earth when the local approximation breaks down.

Let \(p,v,a\) be the satellite's position, velocity and acceleration at one instant in Earth-centered, Earth-fixed coordinates. A receiver at unknown \(r\) is fixed on the zero-height WGS84 ellipsoid. Its slant range is \(\rho=\|p-r\|\), and \(u=(p-r)/\rho\) points from the receiver to the satellite. Assume the two measurements have been corrected for clock bias and drift. Write \(g=\dot\rho\) (positive when receding), \(h=\ddot\rho\), \(V=\|v\|\) and \(\theta=\angle(u,v)\).

## The two relations

\[
g=V\cos\theta,\qquad h=a\cdot u+\frac{V^2\sin^2\theta}{\rho}.
\]

The first relation fixes a cone around the velocity vector. The second follows because \(\dot u=(v-gu)/\rho\). Even at constant satellite velocity the range rate changes because the line of sight turns. At a given transverse speed this turn is faster for a closer receiver. In the constant-velocity limit the range is simply \((V^2-g^2)/h\). With orbital acceleration, the corresponding formula at a trial direction is

\[
\rho(u)=\frac{V^2-g^2}{h-a\cdot u},\qquad r=p-\rho(u)\,u.
\]

## Exact rotating-Earth construction

Take any orthonormal \(e_1,e_2\) perpendicular to \(\hat v\). For \(|g|<V\), every admissible direction is

\[
u(\phi)=(g/V)\hat v+
\sqrt{1-(g/V)^2}\,[e_1\cos\phi+e_2\sin\phi].
\]

This leaves just the azimuth \(\phi\). Let \(K=V^2-g^2\), \(D=h-a\cdot u(\phi)\) and \(Q=\operatorname{diag}(R_e^{-2},R_e^{-2},R_p^{-2})\) for the ellipsoid's equatorial and polar radii. Substitution into \(r^\mathsf TQr=1\) gives

\[
(Dp-Ku)^\mathsf T Q(Dp-Ku)-D^2=0.
\]

Both \(u\) and \(D\) are affine in \(\cos\phi,\sin\phi\). With \(t=\tan(\phi/2)\) the last equation is a polynomial of degree at most four after clearing \((1+t^2)^2\). Test the omitted angle \(\phi=\pi\) separately. Retain positive ranges with \(D>0\), a visible satellite \((Qr)\cdot u\geq0\), and agreement with the original two measurements. This gives up to four isolated mathematical candidates for generic geometry. At \(|g|=V\) the cone collapses to a single ray and \(h=a\cdot u\); intersect the ray directly with Earth. Near tangencies, small measurement errors can move or eliminate intersections.

## A shorter formula for a circular orbit and spherical, nonrotating Earth

Let \(S=\|p\|\) be the orbit radius, \(R\) the Earth radius, and \(\omega=V/S\). The satellite moves in a circle, so \(\rho^2=S^2+R^2-2p(t)\cdot r\) is a constant plus a sinusoid. Differentiating twice gives the range quadratic

\[
g^2+\rho h=\tfrac{\omega^2}{2}(S^2+R^2-\rho^2).
\]

For a visible receiver this gives the physical positive range. In axes pointing radially outward, along the satellite velocity, and normal to the orbital plane, the ground coordinates are

\[
r_1=\frac{S^2+R^2-\rho^2}{2S},\qquad
r_2=-\frac{g\rho}{V},\qquad
r_3=\pm\sqrt{R^2-r_1^2-r_2^2}.
\]

The sign is the left/right ground-track ambiguity. At 550 km altitude directly overhead, a circular satellite gives \(g=0\) and \(h=V^2/(550\,\mathrm{km})-\mu/S^2\), about 96 m/s². Both the magnitude of the slope and its nonzero value at closest approach follow from the geometry.

## Check on the archived 256-site simulation

Using the simulated SGP4 Earth-fixed states, exact geometric midpoint \(g,h\), and the WGS84 ellipsoid, the quartic recovered the generated receiver to numerical precision in **256/256** cases. It returned **two visible locations in 246 cases** and **one in 10**. Among the two-solution cases, the median straight-line distance between candidates was **1,825 km** (10th–90th percentile **342–3,498 km**). This is a numerical test of the geometry with perfect inputs. The receiver location entered only after candidate generation to score the result. [Per-case outputs](roots-by-case.csv) · [Solver](solve.py)

![Two exact measurement contours intersect in two places](two-solutions.png)

## What uncertainty can we get from FULLSAMP07?

The production result gives one winning midpoint position and velocity per random frame fold, its modeled acceleration, the eligible trajectory families, and their scores. The full coordinates of the alternative families can be recovered by replaying the archived carrier data. The production result contains no calibrated six-dimensional state covariance. For receiver localization we repeated the fit with the station coordinates, local horizon gate and station-centered search bounds removed. The resulting trajectories use XYZ radio evidence and an orbital prior; the receiver location remains unknown to the inverse. [State reconstruction and provenance](uncertainty/state/README.md) · [Receiver-blind satellite fit](../blind-state/RESULTS.md)

| Source | What we carry into the calculation | Interpretation |
|---|---|---|
| Four random frame folds | The four winning \((p,v)\) states | Repeatability under frame removal. The folds share training data and hardware biases. |
| Other eligible trajectories | Each distinct state, its score-derived weight and its acceleration | RF ambiguity. Four of six clips retained 2.0–16.3% weight on positions more than 100 km from the central winner. These weights are modeling choices. |
| Frame timing from the same IQ | Midpoint range rate, slope and their two-dimensional bootstrap covariance | Precision of the timing fit. Shared frames can correlate the timing and trajectory estimates. |
| Earlier orbit comparisons | Ten paired six-component RF-minus-candidate-TLE discrepancies in radial, along-track and cross-track coordinates | A separate sensitivity to common error. It includes reference-orbit and time errors. |
| Absolute timing bias and drift | A stated nuisance prior for each | The single clip cannot separate these completely from geometric motion. |

The four winning positions agreed to within **0.64 mm of their fold median** on every clip. That agreement describes optimizer repeatability. On one clip the entire candidate population had submillimetre spread while the discrepancy from its associated causal orbit was **9.12 km**. Compressing the four winners into one Gaussian would miss both common error and distant alternatives. [Per-recording spread](uncertainty/state/spread-by-recording.csv)

## How the errors move each analytic root

Write \(F(s,r)=(g,h)^\mathsf T\), with \(s=(p,v)\) and acceleration determined by the orbital model. At a visible root, let \(\ell=(E,N)\) be a small displacement in local east and north metres. Define \(G=\partial F/\partial\ell\) and \(H=\partial F/\partial s\). The observed timing pair is \(z=F(s,r)+b+\epsilon\), where \(b\) contains rate bias and drift. Linearizing at that root gives the compact uncertainty relation

\[
\boxed{\delta\ell=G^{-1}\bigl(\delta z-\delta b-H\,\delta s\bigr).}
\]

In words, first express the uncertainty in satellite position and velocity as an equivalent error in the two radio measurements. Combine that with timing error. The angle at which the two geographic contours cross then converts those errors into metres east and north. Nearly parallel contours make \(G\) close to singular and can greatly amplify a small error.

For a single trajectory mode, let \(C_s\) be its local state covariance, \(C_z\) the timing covariance and \(C_b\) an independent clock-nuisance covariance. Because both estimates can share IQ, also allow \(C_{sz}=\operatorname{Cov}(\delta s,\delta z)\). The covariance of the geographic displacement is

\[
\begin{aligned}
R &= C_z+C_b+H C_s H^\mathsf T-H C_{sz}-C_{sz}^\mathsf T H^\mathsf T,\\
C_{EN} &= G^{-1}R\,G^{-\mathsf T}.
\end{aligned}
\]

The eigenvectors of \(C_{EN}\) give the directions of the uncertainty ellipse. Its nominal 90% semiaxes are \(\sqrt{4.605\,\lambda_i}\) for a locally Gaussian two-dimensional error. Use \(C_s\) **within one mode** and propagate widely separated satellite states separately. In a small-noise uniform-area approximation the probability mass near each distinct interior root also depends on \(1/|\det G|\); two exact answers need not receive equal weight. The detailed derivation includes the acceleration derivatives, clock cross terms, and finite-difference checks at all 502 exact roots in the 256-site experiment. [Jacobians and branch probabilities](uncertainty/math/DERIVATIVES.md)

### Worked rooftop example

The first recording, 054107Z-02, had apparent rate **−1,931 m/s** and slope **+70.3 m/s²**. At one of its two exact roots, the following are first-order 90% ellipse **semiaxes**, each conditional on the same winning trajectory and receiver branch.

| Source of uncertainty | Minor × major semiaxis |
|---|---:|
| Finite-sample uncertainty in the timing fit | 0.093 × 305 km |
| Clock rate-bias and drift assumptions | 59.6 × 445 km |
| Historical correlated satellite-state spread | 3.21 × 11.34 km |
| All three, under independence in this example | 60.9 × 540 km |

The historical state discrepancy also shifted the linearized center by **3.22 km east and 0.48 km north**. A mean shift and an uncertainty width describe different effects. At the scale of the combined ellipse the exact nonlinear measurements departed substantially from the linear prediction. Two of the six clips had no exact visible root for the nominal winner and uncorrected clock values. A soft measurement likelihood still assigns geographic support in those cases. [All roots and source contributions](uncertainty/math/local-branches.csv)

## Combining the branches over Earth

For satellite hypothesis \(s_k\) with weight \(w_k\), let \(L_k(r)\) be the joint likelihood of the measured rate and slope after allowing for timing uncertainty and clock bias. With an area prior \(\pi_A(r)\), the geographic density is

\[
p_A(r\mid\mathrm{RF})\ \propto\
\pi_A(r)\sum_k w_k\,\mathbf{1}_{\mathrm{visible}}(r,s_k)\,L_k(r).
\]

This calculation keeps the satellite alternatives, the two possible receiver branches and the geometric horizon. It also works when the noisy mean measurements do not intersect. For the historical-error sensitivity we used ten equal-weight realizations for every satellite hypothesis. We subtracted each historical **paired** RF-minus-reference position and velocity error in its orbital basis, then recomputed Earth-fixed acceleration. This gave 980 joint states across six recordings. The observed along-track position and radial velocity errors had correlation **−0.997** in the ten donors. Independent per-axis draws would discard that orbital-phase relationship. This historical error component is separate from the RF-measured alternatives. [Transferred states](uncertainty/state/blind-candidate-plus-transfer.csv) · [State moments and cross terms](uncertainty/state/moment-matrices.csv)

### Six one-second recordings

All columns below use the same stationary WGS84 surface prior, include water, and score a clip independently of the other five. The first three columns use the same measured timing covariance, a zero-centered 1 ppm rate-bias prior (about 300 m/s) and a 15 m/s² clock-drift floor. Only the last column changes that floor to 50 m/s². The single trajectory is the actual fold winner closest in total position distance to the other winners. Areas are nominal 90% regions in **thousands of km²**.

| Recording (UTC label) | One winner | RF alternatives | Alternatives + historical state errors | Same states, larger drift |
|---|---:|---:|---:|---:|
| 054107Z-02 | 517 | 745 | 750 | 1,123 |
| 055955Z-01 | 171 | 225 | 228 | 1,056 |
| 111638Z-02 | 136 | 144 | 146 | 1,518 |
| 122647Z-01 | 699 | 744 | 746 | 1,168 |
| 151721Z-03 | 132 | 132 | 135 | 868 |
| 172554Z-01 | 69 | 70 | 73 | 845 |
| **Median** | **153** | **184** | **187** | **1,090** |

The first recording was particularly sensitive to how alternative trajectories were weighted. Giving distinct candidates equal weight within each fold raised its area from **745,000 to 1.93 million km²**. Changing the grid spacing from 0.25° to 0.125° changed the areas across all six model variants by at most **0.32%**. Geographic cells are ranked by density and integrated with their WGS84 surface areas. [Full area comparison](uncertainty/grid-0.25/regions.csv)

![Receiver densities and 90% contours for the first rooftop recording](uncertainty/uncertain-intersections.png)

![Receiver area by recording and source of uncertainty](uncertainty/area-ablation.png)

### Dependence from using the same recording

The timing and XYZ archives originally assigned different fold labels to many of the same frames. We matched **2,718 of 2,719** supported timing measurements to native RF slots and refitted the clock using the corresponding physical-frame exclusions. We then compared pairing each state with its own timing fit against mixing the four timing fits independently. Both calculations preserved the same alternatives, marginal timing uncertainty and nuisance assumptions. The median absolute change in 90% region area was **0.082%**, with a maximum of **2.55%**. This controls shared frame-subset variation. A common oscillator or orbit error can survive every fold. [Shared-frame test and figure](uncertainty/clock/RESULTS.md)

## What the uncertainty calculation predicts correctly

In the 256-site simulation we held the true clock measurements fixed and perturbed only the satellite states by the earlier RF-like position/velocity discrepancies. The correct simulated receiver branch survived in **251/256** cases. On those branches the exact displacement was **4.68 km median** and **11.34 km at the 90th percentile**. The first-order formula predicted those displacements with errors of **2.75 m median** and **22.6 m at the 90th percentile**. Five cases lost the exact intersection; four of those had nearly tangent measurement contours before the perturbation. These figures isolate the state contribution on the known simulated branch. They do not measure total receiver error with real clock noise. [Exact versus linear replay](uncertainty/state/global-check.json)

**Recommendation.** Keep FULLSAMP07 for published satellite trajectories. For receiver location, carry forward the receiver-blind candidate states and a joint rate/slope measurement with its covariance. Report the nonlinear geographic density and its sensitivity to clock drift and trajectory weights. Use the analytic ellipses for explaining individual uncertainty sources. The earlier global noisy experiment's nominal 90% region contained **195 of 256** test sites (76.2%); the six rooftop captures and these derivative checks do not establish 90% geographic coverage for the new model. [Global coverage experiment](../REPORT.md) · [Filter recommendation](../../20261206-filter-uncertainty/REPORT.md)
