# Independent audit criteria

These criteria apply to the controlled experiments in this audit. They
do not certify an observatory or define universal detector thresholds.

- Compare deterministic float64 calibration arithmetic against a direct
  independent expression with relative and absolute tolerances of
  `2e-12` on the controlled inputs. Inspect negative signals, invalid
  denominators and nonfinite inputs separately.
- For 200,000 independent Gaussian trials, require a centered first-order
  variance to agree within 2% and a one-sigma interval to cover within
  one percentage point of 68.27%. For normalized two-pixel covariance
  require agreement within 2% against direct nonlinear simulation at
  input noise below 0.1% of signal. Disclose the separate low-count
  Poisson results and any model bias.
- Require exact DQ bits for deterministic defect maps, saturation, missing
  pixels and invalid flat denominators. Require detection of the central
  isolated pulse in the controlled candidate test. Record separately
  how the same test handles a spatially resolved PSF, a subpixel impulse
  indistinguishable from a cosmic ray, a streak and extended emission.
  One scene measures neither a sky-population false rate nor completeness.
- Require verified WCS to satisfy the configured match-count, geometrical
  coverage and residual criteria, using independent held-out stars.
  Report actual RMS and field scope. A candidate without independent
  evidence does not pass astronomical validation.
- Require byte-identical original and copy manifests, and verify FITS
  structural, pixel, provenance and status constraints. Strict rejection
  of unsuitable data is an expected result.
- Exercise 3856 × 2180 arrays under the configured 1024 MiB single-worker
  synthetic working-array budget and report observed process memory
  separately. Timing is a measurement, not a portable pass criterion.
  Image-sized dense covariance is out of scope for the implemented model.
- Flux recovery, photometric repeatability, time-series recovery,
  reprojection, convolution covariance, continuum subtraction and line
  ratios need implemented public workflows before acceptance experiments
  can be specified for those modules. They receive no passing result
  from an upstream calibration or WCS test.
