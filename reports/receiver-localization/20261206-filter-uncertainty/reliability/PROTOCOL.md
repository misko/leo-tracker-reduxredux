# Predictive uncertainty for a held radio sign

Use the frozen ten development and six confirmation recordings and the common random physical-frame folds from the preceding sweep. Score the completed clip on every previously qualified target sign. Neither the held sign nor its amplitude enters its own forecast. The two readers see the same IQ. The outcome is agreement with their qualified sign.

Test two separate interventions.

1. Use the development FULLSAMP07 predictions to estimate how well each axis and bit predicts a held target sign above the mean at the three displaced controls. Use the positive excess as a fixed carrier weight when updating the existing 192-frame particle bank. Compare the original 16–42 band, weighted 16–42, uniform 0–63, and weighted 0–63. Each update uses its original normalized evidence and the completed-clip likelihood multiplier of two. Compare held agreement and all three controls. This couples forecast skill and reader noise and makes no claim to estimate transmitter error.
2. Score calibrated probabilities for the previously tuned EKF, PF and FULLSAMP07. Use a constant reliability learned on development as a baseline, then condition on predetermined bit bands (0–15, 16–27, 28–42, 43–51, 52–62 and 63). For the PF add five equally spaced bins of native majority probability. Shrink sparse bins toward the band mean with 100 pseudocounts. Keep the predicted sign fixed. Score Brier loss on the six reserved recordings and compare to the native PF vote. The point-estimate methods do not publish native bit probabilities.

Replay the archived target and displaced counts for each baseline on every scan. Report uncertainty using paired whole-recording resampling on the six distinct reserved groups. No TLE enters training or calibration. The same scans have been used in previous studies.

A follow-up after completion of the parallel PF candidate-refresh experiment applies the frozen calibration design to its development-selected completed-clip arm. Replay that arm's published per-scan counts at all placements. The six reserved recordings overlap the preceding tests.
