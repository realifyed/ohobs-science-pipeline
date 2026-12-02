# Calibration and uncertainty model

The matched-dark correction is S = (R - D) / F, where F is the normalized
offset-corrected flat. D includes electronic offset and dark signal at the
science exposure and operating settings. Flat-darks correct flat exposures at
their own duration. Bias-only correction is enabled only by measured negligible
dark evidence and independent zero-exposure references.

For ADU data with measured gain g, the default first-order marginal variance is

V(S) = [max(R-D, 0)/g + T + V(D) + S² V(F)] / F².

T estimates one exposure's read plus dark-shot variance from temporal dark
samples. Electron-unit inputs use gain one. A separately evidenced independent
expected photon signal can replace the observed plug-in signal in the photon
term and flat derivative. The calibrated numerator remains observed.

This model assumes independent science and offset/flat references. Shared input
sets are rejected. Normalization is treated conditionally; full spatial
covariance, calibration drift, systematics and independent-expectation model
uncertainty are not propagated. At low signal, clipping the plug-in photon
estimate biases variance. Unknown ADU gain leaves ERR unavailable rather than
inventing a noise model. ERR is sqrt(variance), not inverse variance.

## Optional mean-normalization covariance

Set `calibration.flat_normalization: mean_covariance` to use the arithmetic
mean of the usable offset-corrected flat pixels as the scale. With independent
pre-normalization pixel estimates `X_i` and their arithmetic mean `M`, the
normalized flat is `F_i = X_i/M`. To first order, for contributing pixels
`Cov(X_i, M) = Var(X_i)/n`. Define `D_i = Var(X_i)/M²` and
`C = Var(M)/M²`. Then the covariance is

```text
Cov(F_i, F_j) = delta(i,j)*D_i + F_i*F_j*C - (F_i*D_j + F_j*D_i)/n
```

The flat FITS stores the diagonal in `VAR`, the `D_i` factors in `CONDVAR`,
and `n` and `C` in the primary header as `NORMN` and `NORMVAR`. Science
`ERR` uses the updated diagonal. The factors describe the shared flat-scale
term. Detector correlations, covariance between exposures that share a
master, and covariance produced by nonlinear or resampling operations
require additional models. The default median normalization still treats
its scale as fixed.

See [assumptions](assumptions-and-limitations.md),
[historical uncertainty evidence](../validation/uncertainty-commissioning-a4.md)
and [RC1 experiments](../validation/release-rc1.md). Synthetic validation does
not substitute for detector characterization or real photometric validation.
