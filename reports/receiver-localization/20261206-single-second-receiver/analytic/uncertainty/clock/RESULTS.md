# Shared uncertainty in the frame clock and the satellite trajectory

The preamble timings and XYZ carrier measurements come from the same IQ. A timing error shared by both can affect the estimated receiver location. On the six archived recordings, pairing the timing and satellite fits that used the same physical training folds changed the nominal 90% receiver area by **0.082% at the median in absolute terms**, and by at most **2.55%**. These figures measure sensitivity to the choice of frames under fixed clock and satellite error assumptions. They exclude biases common to all four fits.

## Matching the physical frames

We checked both XYZ input hashes and the archived velocity-diagnostic hash. We linked timing anchors to clean native XYZ rows by recording, clock and slot. Matched start times differed by at most 8.34 ns, half a 60 MS/s sample. **2,718 of 2,719** anchors matched. One anchor in 055955Z-01 was unavailable for paired refitting. The two products used different fold assignments in **2,000 of the 2,718** matched rows. Reusing the timing report's existing labels would have paired different physical rows. We used the native XYZ labels.

For each fold we fitted a quadratic to the arrival-time residual of the other three folds, centered at 0.5 s. For residual \(d(t)\) in seconds the recorded timing convention is \(z=(-c_{\rm light}d'(0.5),-c_{\rm light}d''(0.5))\), in m/s and m/s². Positive geometric rate means receding. This timing sign follows a previous rooftop comparison with orbit signs. Absolute rate can contain receiver and satellite clock offsets. Their drift can also affect the slope. The full-anchor replay reproduced the earlier estimates and the covariance of a bootstrap using 25-slot physical blocks. The six measured timing standard errors are conditional sampling errors under that model. [Frame-timing evidence and sign selection](../../../rates/RESULTS.md)

![Sensitivity of the six clock fits to omitting each trajectory-training fold](clock-folds.png)

## Paired timing and satellite modes

Let \(s_i,w_i\) be a receiver-blind satellite candidate and its RF sensitivity weight, and \(f_i\) the physical frame fold left out in fitting that candidate. Each fold carries total weight 1/4. Let \(\hat z\) be the whole-second timing observation and \(\hat z_{-f}\) the estimate trained on three folds. Define \(\delta_f=\hat z_{-f}-\frac14\sum_j\hat z_{-j}\). We pair each candidate with timing value \(\hat z+\delta_{f_i}\). Its marginal mean equals the full-anchor estimate even if dropping the one unmatched anchor slightly changes the timing fit.

The descriptive six-by-two shared perturbation is \(C_{sz}=\frac14\sum_f(\bar s_f-\bar s)\delta_f^\mathsf T\), using the candidate-weighted within-fold mean \(\bar s_f\). In a local residual \(F(s,r)-z\), the corresponding linear covariance terms are \(-J_s C_{sz}-C_{sz}^\mathsf T J_s^\mathsf T\). Four overlapping training complements give at most three independent centered contrasts. They cannot establish the twelve entries as a population cross-covariance. The CSV contains one descriptive block per recording, with state components in m or m/s.

For the nonlinear check we used the full discrete satellite mixture at each geographic cell. We compared the paired timing components with the product of the same satellite and timing marginals (all four timing assignments given equal weight for each candidate). The within-component timing covariance was \(C_\mathrm{block}-\frac14\sum_f\delta_f\delta_f^\mathsf T\), positive definite for all six. Thus both full timing mixtures have exactly the original block-bootstrap covariance. This avoids counting fold spread twice. The maps shared the same area prior, 5 km/20 m/s per-axis satellite floor, zero-centered 1 ppm clock-bias prior, 15 m/s² clock-drift floor, physical range-rate sign, visibility test and 0.25° grid from the previous rooftop comparison.

| Recording (UTC label) | Range of four rate estimates (m/s) | Range of four slopes (m/s²) | 90% area change from pairing | Total variation × 100 |
|---|---:|---:|---:|---:|
| 054107Z-02 | 0.454 | 4.00 | −2.55% | 0.481 |
| 055955Z-01 | 0.194 | 1.40 | −0.63% | 0.383 |
| 111638Z-02 | 0.215 | 1.59 | −0.01% | 0.012 |
| 122647Z-01 | 0.159 | 2.04 | +0.15% | 0.294 |
| 151721Z-03 | 0.141 | 2.23 | +0.00% | <0.001 |
| 172554Z-01 | 0.118 | 0.89 | −0.01% | 0.009 |

For the most sensitive recording, 054107Z-02, the 90% area decreased from **752,274 to 733,058 km²**. The largest total variation distance was approximately 0.00481. For any geographic event, the probability assigned by these two maps therefore differed by less than **0.482 percentage points** on this sample. A frequency-reference error, clock drift, data-dependent frame selection, or trajectory bias shared by all folds can survive every comparison here. The common clock and orbit errors still need an external reference or an explicit prior. [Per-fold timing and covariance](fold-timing.csv) · [Shared six-by-two terms](between-fold-cross-moments.csv) · [Paired map checks](pairing-areas.csv) · [Reproduction](paired.py)
