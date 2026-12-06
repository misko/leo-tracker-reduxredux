# How uncertainty moves a receiver-location solution

A noiseless location is the intersection of two curves on Earth. Locally, uncertainty moves each curve along its normal. The angle at which they cross matters as much as the precision of either measurement. A shallow crossing can turn small velocity or clock errors into a long geographical uncertainty region.

## Shared definitions and signs

Use an Earth-centered, Earth-fixed satellite midpoint state \(s=(p,v)\), with acceleration \(a(s)\) in the same frame. Let \(r\) be a stationary receiver on WGS84. Define \(q=p-r,\;\rho=\|q\|,\;u=q/\rho,\;T=I-uu^\mathsf T,\;g=u^\mathsf T v,\;w=Tv=v-gu\). The measured quantities at that same instant are range rate \(g\) (positive receding) and range acceleration \(h=u^\mathsf T a+w^\mathsf T w/\rho\). Write \(F=(g,h)^\mathsf T\). The clock-sign convention has to be applied to the measurements and their correlations before comparison with \(F\).

Define the following two rows, which describe how the measurements respond to line-of-sight displacement at fixed \(v,a\):

\[
D=\frac{w^\mathsf T}{\rho},\qquad
E=\frac{(Ta)^\mathsf T}{\rho}
-\frac{2g w^\mathsf T+(w^\mathsf T w)u^\mathsf T}{\rho^2}.
\]

Let \(A_p=\partial a/\partial p,\;A_v=\partial a/\partial v\). Let \(B=[e_E\ e_N]\) be unit east and north tangent vectors at the candidate receiver, so local displacements \(\delta l=(\delta E,\delta N)^\mathsf T\) are in metres. The satellite and receiver Jacobians are

\[
H_s=\frac{\partial F}{\partial s}=
\begin{bmatrix}
D & u^\mathsf T\\
E+u^\mathsf T A_p & 2D+u^\mathsf T A_v
\end{bmatrix},\qquad
G=\frac{\partial F}{\partial l}=-\begin{bmatrix}D\\E\end{bmatrix}B .
\]

The receiver derivative holds the spacecraft dynamics fixed. For the archived FULLSAMP07 midpoint force \(a=-\mu p/\|p\|^3-2\Omega v-\Omega^2p\), the skew matrix \(\Omega\) represents the Earth rotation cross product. Thus \(A_p=\mu(3pp^\mathsf T/\|p\|^2-I)/\|p\|^3-\Omega^2\) and \(A_v=-2\Omega\). If an independent acceleration estimate contributes extra uncertainty, its Jacobian is \(\left[\begin{smallmatrix}0\\u^\mathsf T\end{smallmatrix}\right]\) and the joint state covariance must contain its cross terms. The short-arc model in [the receiver study](../../../map_receiver.py) determines acceleration from position and velocity.

## From a shared recording to a residual covariance

At the true receiver define state and clock measurement errors as estimate minus truth. Let \(z\) denote the observed \((g,h)\) before removing the nuisance clock contribution \(b=(\text{rate bias},\text{linear drift})\). The residual used for local inversion is \(\widehat z-\widehat b-F(\widehat s,r)\). Its first-order error is \(\delta z-\delta b-H_s\delta s\). If nuisance uncertainty is independent of the other errors, its covariance is

\[
R_{\rm eff}=
 C_z+C_b+H_s C_s H_s^\mathsf T
 -H_s C_{sz}-C_{sz}^\mathsf T H_s^\mathsf T ,
\quad C_{sz}=\operatorname{Cov}(\delta s,\delta z).
\]

The two cross terms have minus signs because the computed state prediction is subtracted from the measured clock observables. If the clock nuisance fit also shares data, apply \([-H_s,\ I_2,\ -I_2]\) to the full joint covariance and its transpose, or use paired draws of state and corrected clock parameters. The joint covariance must be positive semidefinite. One can instead compute the variance of the *paired residual* for each candidate receiver. The four overlapping delete-fold fits supply a sensitivity diagnostic. Treating them as four independent orbits would understate common error. When a FULLSAMP07 trajectory has several plausible, separated states, propagate each mode independently and retain its weight. Adding their between-mode dispersion to every component's covariance would count that dispersion twice. Preserve the timing epoch common to the frame measurements and its accompanying RF state; propagation against an external epoch can introduce an additional shared time error.

If the shared correlation is unknown, it need not be assumed zero to obtain a directional bound. For any fixed measurement projection \(d\), let \(\sigma_z^2=d^\mathsf T C_zd\) and \(\sigma_s^2=d^\mathsf T H_sC_sH_s^\mathsf T d\). The SD of that projected residual lies between \(|\sigma_z-\sigma_s|\) and \(\sigma_z+\sigma_s\) before adding independent nuisance noise. These pointwise bounds follow from Cauchy–Schwarz. They do not specify a unique two-dimensional ellipse or its coverage.

## The uncertainty of each exact branch

At an isolated root with a nonsingular \(G\), the implicit-function theorem gives \(\delta l=G^{-1}(\delta z-\delta b-H_s\delta s)\). In a locally Gaussian approximation,

\[
C_l=G^{-1} R_{\rm eff} G^{-\mathsf T}
=(G^\mathsf T R_{\rm eff}^{-1}G)^{-1}.
\]

The eigenvectors of \(C_l\) give ellipse directions. Nominal 90% ellipse semiaxes in metres are \(\sqrt{4.60517\,\lambda_i(C_l)}\). The ellipse is conditional on its branch, the uncertainty scales, and locally constant prior and covariance. A local tangent-plane ellipse can extend below the horizon or through areas with markedly different geometry. If either clock offset or drift is diffuse, its measured coordinate loses information. An unbounded level offset leaves an acceleration-only variance \(R_{hh}\) on marginalization. If both are unbounded, these two summaries leave only the visibility prior.

For small noise at distinct interior roots, a change of variables from tangent coordinates to observables gives leading integrated mass for satellite mode \(k\), receiver root \(j\),

\[
M_{kj}\;\propto\; w_k\,\pi_A(r_{kj})\,P(\mathrm{reception}\mid r_{kj},s_k)
\big/|\det G_{kj}|.
\]

Here \(\pi_A\) is density per square metre, \(w_k\) a satellite-mode weight, and \(P(\mathrm{reception}\mid r,s)\) includes the visibility rule. This formula assumes a normalized narrow likelihood. Where modes meet, extend past the horizon, or differ strongly in width, evaluate the normalized likelihood on the whole WGS84 surface. A Gaussian component on the measurement residual supplies both the exponential of its quadratic form and the \(1/\sqrt{\det R_{\rm eff}}\) factor. Correlated non-Gaussian empirical paired errors can directly replace the Gaussian density. Predicted geographic coverage must be tested on withheld locations.

## Numerical checks

Central finite differences checked both observables against all six satellite-state and both receiver tangent derivatives at **all 502 visible roots** in the 256-site simulation. The satellite check holds each simulated reference acceleration fixed at its midpoint value while perturbations follow the archived local force-law derivatives. The receiver perturbations stay on the WGS84 surface. The independently computed satellite Jacobian agreed with the existing range-geometry implementation. [Reproduction script](verify.py)

The local approximation was also tested over 16 perturbation directions at each root. The stress test used the centered covariance of the 66 calibration spacecraft's paired timing residuals as a measurement scale (standard deviations 607 m/s and 12.5 m/s²). Satellite state was fixed for this diagnostic. At one hundredth of that covariance's unit Mahalanobis radius, the median root's worst deviation from its linear prediction was **0.92%** of the requested measurement change. At full unit radius, **all 502** roots exceeded **10%** in at least one direction, and local ellipses crossed the geometric horizon at **346 of 502** roots. This shows why a local covariance ellipse alone can fail even when its derivatives are correct. The experiment measures approximation error and horizon crossing, with no new independent coverage claim. [Numerical results](verification.json) · [Branch diagnostics](branches.csv)

## Worked example from the rooftop

For each real clock, use the same representative satellite state as the global one-winner baseline: take the actual blind fold winner whose position is closest in summed distance to the other three. Solve the exact quartic for its raw apparent rate and slope at zero added bias. The first, second, fifth and sixth clocks each had two visible solutions. The third and fourth, 111638Z-02 and 122647Z-01, had no exact visible intersection for that representative state and these raw measurements. With finite noise, those cases can still have a defined likelihood across Earth.

The first clock, 054107Z-02, gave an intersection at 35.5520°N, 120.7685°W. The table gives conditional tangent-plane semiaxes for this branch under a Gaussian approximation. Each row except the last propagates a single uncertainty source. The orbital row uses the centered population covariance of the exact two-observable predictions for the ten transferred satellite states attached to this winner. Each donor keeps its paired position and velocity perturbation. The donor mean changes the local branch center by **3.22 km east and 0.48 km north** in the linear approximation. This center shift is reported separately from its spread.

| Uncertainty propagated | Nominal 90% minor semiaxis | Nominal 90% major semiaxis |
|---|---:|---:|
| Within-clip clock sampling covariance | 0.093 km | 305 km |
| 1 ppm rate-bias SD and 15 m/s² drift SD | 59.6 km | 445 km |
| Ten-donor orbital discrepancy spread | 3.21 km | 11.34 km |
| All three, assuming independent sources | 60.9 km | 540 km |

On 32 boundary directions of the combined ellipse, the largest error in its linearized measurement prediction was **1.39 times** the intended standardized excursion. Its shape is a local sensitivity illustration. The global surface map integrates through the curved region directly. [Every branch and uncertainty component](local-branches.csv) · [Count of roots by recording](local-branches.json) · [Reproduction](roof_branches.py)
