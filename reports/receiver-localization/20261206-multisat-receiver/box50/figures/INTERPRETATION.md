# How much can the signal add inside a known square?

Picking the center of a 50 × 50 km square is already a 20 km median estimate when a stationary receiver is uniform inside it. The exact median is 19.95 km, the 90th percentile is 27.88 km, and even a corner is only 35.36 km away. Each horizontal coordinate has standard deviation 14.43 km. In the 2,048 random box placements used here the center gave 20.04 km median and 27.34 km at the 90th percentile. [Square distribution and numerical values](information.json)

At sixteen emitters, the bounded Student posterior mean reduced median receiver error to 12.99 km. The mean paired improvement over the center was 5.37 km, with a 95% site-bootstrap interval of 4.96–5.76 km. The median of the individual paired improvements was 5.96 km. Both quantities pair each RF estimate with its own box center. Comparing the two group medians gives a 7.05 km difference. The Student estimate beat the center in 73.1% of sequences. [Paired errors, uncertainty and checks](results.json)

![Paired point estimates and observed receiver errors](box-localization.png)

## When does the box sharpen?

The hidden offset from the center determines how much improvement is available in a given trial. When the receiver was within 10 km of the center (241 sequences), its median center error was 6.99 km and its sixteen-satellite Student error was 10.73 km. RF beat the center in 24.1%. When the receiver was more than 20 km from the center (1,027 sequences), the corresponding medians were 24.24 km and 14.65 km. RF beat the center in 88.3%. The true offset is known only during simulation scoring.

The solver can use its own fitted region size as a rough indicator of difficulty. With sixteen observations, the quarter of sequences with the smallest fitted 90% regions had 9.95 km median error, with 51.0% within 10 km. The quarter with the largest regions had 16.24 km median error, with 21.7% within 10 km. Each group contained 512 sequences. These groups reuse the evaluated simulations. Their rates have yet to be replicated on a different receiver. [Conditional results](conditional.json)

![Size and empirical coverage of the nominal 90% regions](box-uncertainty.png)

## How strong is the RF information inside the box?

In the Gaussian timing model, a typical sixteen-emitter geometry had local RF-only standard errors of 36.4 km along its better determined direction and 59.2 km along its weaker direction. The corresponding expected-information scales using the heavy-tailed Student model were 11.0 km and 18.4 km. The prior's own 14.43 km spread along either axis explains why one RF direction can improve substantially while the other remains hard to narrow. Across 2,048 skies, 84.0% of the sixteen-emitter geometries had Student information stronger than this prior along at least one direction. Only 14.4% cleared the same threshold on both. At four emitters these fractions were 11.5% and 0.1%.

This diagnostic differentiates the predicted range rate and acceleration with respect to local east and north at the simulated receiver. Each calculation fits a shared unknown clock bias and drift with the same prior scales used in the main study. For two-dimensional Student scatter S and degrees of freedom ν, expected information for the location of a residual pair is (ν + 2) / (ν + 4) times the inverse scatter. A pooled orbit-error contribution approximates the effect of uncertainty in the emitter state. An equivalent Gaussian prior with variance 50²/12 km² per axis is convenient for interpreting curvature. The actual bounded likelihood uses the full flat square, real state estimates for each simulated visit and an elevation-visibility factor. These length scales describe typical local information. [Method and per-sequence values](local_information.py) · [Machine-readable results](information.json)
