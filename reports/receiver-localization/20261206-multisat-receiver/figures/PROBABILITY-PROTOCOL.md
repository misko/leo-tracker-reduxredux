# Geographic prediction check

The outcome is whether the posterior point estimate lies within 100 km of the true receiver. Thresholds and methods below were fixed before computing the geographic predictions.

- The primary surface smoother uses an isotropic Gaussian kernel on Earth with a great-circle distance scale of 1,500 km. The 750 and 3,000 km scales are sensitivity checks. Each site contributes its observed fraction from eight sequences. Two sites' weight at the global proportion stabilizes estimates in sparse areas.
- At each of the 256 held-out sites, fit the smoother and its global proportion using the other 255 sites. Compare the predictions with the global rate computed from the same 255 sites. Evaluate Brier loss on every individual held-out outcome, paired between the two predictors. A negative difference in loss favors the spatial model.
- Resample the 256 vectors of per-site paired losses for approximate 95% intervals. The evaluation keeps all observations from a location together. These intervals condition on the archived epochs, orbit library and noise population.
- Map the primary fit on a 5° grid. Show the observed site rates, float-valued predictions and site-bootstrap intervals, and export effective local site support. A geographic pattern warrants predictive interpretation only if the held-out results support it. The sensitivity scales do not replace the prespecified primary.
