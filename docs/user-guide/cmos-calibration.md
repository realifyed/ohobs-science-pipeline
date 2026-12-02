# Detector-aware CMOS calibration

Light and flat exposure times serve different purposes. Choose each light exposure
for the target and each flat exposure for enough illumination within the camera's
measured linear response. Twilight brightness changes, so several lengths can
belong to the same flat stack. OSP groups those flats by detector settings,
temperature and optical configuration, including filter. It subtracts a suitable
additive reference from each frame, masks invalid pixels, divides each corrected
frame by its own median, and averages the normalized responses. It applies a final
median scale to the resulting master flat.

A capped frame measures the electronic offset, the exposure-dependent dark signal
and their spatial patterns together. An exposure-matched capped master removes
both, so it needs no separate bias frame. Some CMOS modes change electronic
offset or gain with exposure or signal. A small average dark current gives no
bound on row bands, hot pixels, glow or exposure-dependent offsets. A CCD
workflow can use a separate bias and scale the remaining dark current when those
components have been shown to behave that way. OSP's CMOS model fits the *total*
additive signal and never scales a raw dark by an exposure ratio. See
[Astropy's flat calibration guide](https://www.astropy.org/ccd-reduction-and-photometry-guide/v/dev/notebooks/05-03-Calibrating-the-flats.html).

## Run a batch

Add this section to your observatory configuration. An empty profile list allows
mixed flat exposures using independently matched capped stacks alone. Paths are
relative to the configuration file.

```yaml
calibration:
  flat_strategy: auto
  detector_profiles:
    - profiles/full-r-minus10
```

```text
osp batch path/to/copied-night --config observatory.yaml --dry-run
osp batch path/to/copied-night --config observatory.yaml
osp report --job JOB_ID --config observatory.yaml
```

The same commands run in PowerShell and Linux shells. Quote paths containing
spaces. Keep work and profiles outside the raw folders. The default configuration
continues to use the RC3 homogeneous master workflow. The current per-flat
workflow uses arithmetic mean combination and median scales. Keep the RC3
workflow when you need its opt-in mean-normalization covariance model.

For each flat OSP tries a compatible matched flat-dark first. It can then compare
eligible profiles and choose among the following corrections using withheld
residuals and the configured limits.

| Method | What OSP subtracts | Evidence needed |
| --- | --- | --- |
| Matched | Mean capped master at the flat exposure | Matching exposure, detector settings, temperature policy and independent samples |
| Representative short dark | Mean capped master at one selected positive exposure | Withheld capped and illuminated sets covering the interval, with sufficiently small absolute and normalized residuals |
| Linear dark | Per-pixel fitted electronic term plus dark rate times exposure | Same withheld checks, independent fit levels covering the interval and validated upper bounds on the spacing between withheld points |
| Bias | Measured zero-exposure bias master | Actual bias frames and withheld checks showing the omitted exposure-dependent signal is within budget |

The profile is specific to the physical camera identity recorded in the data,
readout, gain/offset settings, geometry including binning and ROI, unit, exact
sensor temperature, origin and optical configuration. Use
`calibration.detector_keys` for camera serial number, acquisition/firmware mode
or other relevant FITS keywords available consistently. Supply a unique
`CAMERAID` or an explicit `overrides.camera` backed by the acquisition log
when the FITS only name the model. Profiles currently
support ADU data and a verified single-conversion-gain mode. A temperature
change requires a separate profile. The selector rejects HDR and unknown modes
for these profile-based alternatives. A matched reference remains available for
HDR; OSP withholds model-derived `ERR` for a FITS readout label containing
`HDR` because a scalar gain can misstate the variance.

Profile-based normalization also requires measured saturation and linearity
limits in `detector`, bound to the acquisition settings. A flat must pass the
usual usable-fraction, signal and configured detector checks. OSP reports
regional illumination changes as a coarse diagnostic. It compares an upper bound
on the normalized effect of the additive residual to the science budget at the
flat's measured median and peak. Inspect frame rejections and matched or profile
dependencies in the batch receipt. Masters store the correction and scale for
each flat. Science FITS contain `FLATCAL`, and `provenance.json` carries the
full strategy, input identities and residual limits. Missing references stop
only dependent exposures. Independent exposures can continue.

## Practical calibration without additional captures

Choose this mode for approximate reduction of an existing dataset. The default
and the `auto` strategy retain their original scientific requirements.

```yaml
calibration:
  flat_strategy: practical
```

Run `osp batch path/to/copied-night --config observatory.yaml` as usual.
OSP first attempts the same matched and validated corrections. If those
are unavailable, it builds or reuses mean dark stacks at three or more
recorded exposure times. The stacks must match the detector configuration
and temperature policy. Science lights still use exposure-matched science
darks. Each flat gets its own additive prediction from the per-pixel fit
`intercept + slope × exposure`, followed by its own median normalization.
Shorter exposures may use the fitted line outside its measured range.
The original raw darks are never multiplied by a flat-to-dark exposure ratio.

The reported electronic intercept and ADU-per-second slope are estimates from
the available capped images. The report also lists sampled in-fit residuals
and temporal dark variance. Those measurements cannot isolate read noise,
establish conversion gain, measure the HDR transition or certify a short-time
offset, linearity or saturation threshold. Temperature matching is exact
by default. A configured tolerance permits pooling with the operator's
stated justification. Keep it narrow enough for the actual sensor state.

Any affected master flat and science FITS have `CALVALID=UNVALIDATED`.
Science products retain `SCI`, `DQ`, QC and astrometry attempts, with
`ERRSTAT=UNAVAILABLE` and an undefined `ERR` plane. The fit and science
dark can share capped samples in this mode. The resulting covariance and
short-exposure systematic error have no measured uncertainty budget.
Such products remain `PARTIAL` even if their astrometry is verified.
The report and provenance list the fitted time range, extrapolation
weights, master IDs and warnings. Strict workflows reject these masters.

## Characterize one configuration

Acquire two separate sets with independent FITS hashes and known capture
settings. Use stable illumination for the lab flat sequence. Keep the fit
and validation captures in separate folders. Choose fit exposures that span
the intended short-flat times and withhold entire intermediate levels where
possible. Repeat across nights or acquisition runs and record setup changes.
At each withheld exposure, take a capped stack and at least one flat at useful
illumination. Use more than the schema minimum wherever per-pixel residuals
are dominated by noise. See the [acquisition plan](../validation/cmos-acquisition.md).

```text
osp camera characterize paired-transfer.json --config observatory.yaml
osp camera dark-profile short-dark-sequence.yaml --config observatory.yaml --output profiles/full-r-minus10
osp camera profile-info profiles/full-r-minus10
```

`camera characterize` uses paired flats and capped pairs to estimate
conversion gain in electrons per ADU in a selected fit interval. Label the
fit interval before looking at holdout levels. Provide a bias pair if you need
measured read noise. The variance intercept from positive-exposure dark pairs
is a diagnostic. Supply `linearity_fraction` when you have a justified response
budget and `saturation_code_adu` only when you have observed clipping at that
code. It reports tested mean raw levels, not a per-pixel linearity certificate.
Measure spatial and repeatability limits before transferring them into
`observatory.yaml`. HDR yields local variance slopes and no scalar gain.
See [EMVA 1288](https://www.emva.org/standards-technology/emva-1288/).

The dark profile sequence has the following fields. File lists below show the
form of the paths. Provide at least three cap frames per level, at least three
distinct fit and withheld levels, and flats at every withheld level. The
numbers illustrate how to express a budget. Derive yours from the photometric
requirements and actual flat signal.

```yaml
fit_darks: [fit/dark-example.fits]
withheld_darks: [holdout/dark-example.fits]
withheld_flats: [holdout/flat-example.fits]
representative_s: 0.2
mode: single
mode_evidence: "Verified acquisition settings and separate photon-transfer measurements"
instrument:
  manufacturer: QHYCCD
  model: miniCAM8
  sensor: Sony IMX585
  camera_variant: null
budget:
  max_residual_adu: 2.0
  max_flat_fraction: 0.001
  max_exposure_gap_s: 0.5
  min_flat_signal_adu: 8000
```

The versioned profile contains fit and withheld hashes, date, software, camera
settings, per-exposure residual statistics and a checksum for `planes.fits`.
The FITS contains double-precision per-pixel parameters and parameter covariance,
representative and optional bias images, temporal variance and residual envelopes.
`profile-info` checks the schema and FITS digest before reporting which methods
pass the saved budget. A freshly computed profile can legitimately certify no
methods. See the [sequence schema](../api/dark-characterization-sequence-schema.json)
and [profile schema](../api/detector-profile-schema.json).

## Interpret uncertainty

The per-pixel additive model fits an intercept at the mean exposure and a slope
in ADU/s. Actual electronic offset at zero is inferred by extrapolation when
zero-exposure data are absent. The slope includes any linear change in electronics
with time, so it is an effective dark rate. Converting it to electrons per pixel
per second requires a separately measured gain and evidence that the slope is
physical dark current.

At exposure time `t`, fitted parameter variance is
`Var(offset) + 2 dt Cov(offset,slope) + dt² Var(slope)`, with
`dt = t - mean_fit_exposure`. The measured residual envelope enters as a
systematic allowance. Flat master variance combines the empirical scatter of
independent normalized inputs with an upper bound on their reference uncertainty,
conditional on their measured scales. For overlapping reference dependencies
OSP sums their per-pixel standard uncertainties before squaring. Reuse of any
science dark samples in a flat correction is rejected. The science error model
in supported modes continues to use photon shot noise, temporal dark spread
including read noise, dark estimator variance and flat marginal variance.

Per-flat median scale uncertainty, spatial and temporal detector correlations,
covariance between different science exposures using the same masters, and
signal-dependent HDR noise remain outside the reported model. The residual
allowance has no asserted probability distribution. Precision photometry
requires instrument-specific uncertainty coverage and repeatability checks.
OSP interpolates within the interval sampled by the fit and withheld checks.
Unsampled transitions can escape those checks, so choose close exposure levels
or acquire matched references wherever behavior is uncertain. Read
[Alarcón et al. on astronomical Sony CMOS testing](https://doi.org/10.1088/1538-3873/acd04a)
and [laboratory testing of HDR astronomical sCMOS](https://doi.org/10.1093/rasti/rzaf049).
