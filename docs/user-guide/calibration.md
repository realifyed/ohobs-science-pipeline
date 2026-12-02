# Calibration masters and selection

For heterogeneous flat exposure times and independently validated CMOS
corrections, see the [detector-aware calibration workflow](cmos-calibration.md).

Use [first reduction](../getting-started/first-reduction.md) for complete CLI
commands. `masters build` accepts explicit FITS paths or discovers the configured
calibration_dir if no paths are supplied. A discovered directory must contain a
compatible homogeneous set, not a mixture of darks, flats and lights.

The registry stores masters under work_dir/masters/ID with master.fits and
manifest.json. Inputs, configuration and software participate in identities;
checksums and transitive flat-dark lineage are checked. `masters list` returns
IDs, kinds and statistics; `masters inspect ID` returns the full manifest.

## Automatic master selection

To reuse a particular registered master without its source dark frames, set
`master_dark_id` at the top level of the run YAML to the ID from `osp masters list`.
`osp batch`, `osp reduce` and `osp calibrate` accept `--dark ID` to override that
setting for one run. Keep the master's FITS file and manifest in the configured
`work_dir` registry.

With no explicit ID, `osp batch` looks for screened raw calibration groups in
the input tree and in `calibration_dir` if configured. It prepares a matched
science dark and a flat corrected by its own matched flat-dark. A raw frame
labeled `DARK` is eligible as a flat-dark if its exposure and detector settings
match the flats and its samples are independent of the science dark for that
light. Explicit `FLAT_DARK` inputs take priority. When a suitable raw group is
unavailable, the batch can reuse a compatible master from the registry. It
records missing or ambiguous matches per light. Tag separate optical setups in
the FITS metadata so their flats can be distinguished.

Single-image reduction can prepare a science dark from `calibration_dir`.
The manual `masters build` workflow remains available for explicit, strict
stacks. Each science product records `DARKID` and `FLATID` and keeps the
flat-dark lineage in provenance.

## Batch calibration screening

The batch rejects duplicate inputs, invalid FITS or settings, and frames with
insufficient usable pixels. It rejects constant flats and checks the fraction
at each flat's highest usable value. That peak-code screen uses a default of
0.99 and is configurable with `calibration.flat_peak_code_fraction_max`.
Physical saturation and nonlinearity are scored using the detector's measured
limits at matching operating settings. Unknown checks are recorded with null
measurements. Set `calibration_screen.require_detector_limits: true` to require
both measurements and a matching screening record for registry reuse.

After flat-dark subtraction, the batch requires positive median illumination.
When noise can be estimated from the matched offset reference or measured
read noise, the default screen also requires median illumination of at least
five times that noise. This is a minimum-signal screen. Supply a measured
`detector.flat_min_signal` in the stored image units when the science requires
a brighter flat. It is bound to the configured characterization evidence and
settings.

The default batch policy requires 95% usable pixels and accepts up to 0.1%
saturated pixels and 0.1% nonlinear pixels, with known defect-map pixels
excluded from the last two fractions. The remaining valid frames must meet
`calibration.min_frames`, and the combined master must meet the configured
usable-pixel fraction. These cutoffs are screening policies. Detector
characterization establishes the physical limits and an independent validation
set establishes suitability for the science. [EMVA 1288 camera characterization](https://www.emva.org/standards-technology/emva-1288/)

## Matching and combination

Detector identity includes camera, model, readout, gain code, offset, binning,
ROI, units, shape and configured extra detector headers. Darks and flat-darks
must match exposure and temperature policy to their target exposures. Science
flat selection matches detector identity, filter, optical identity and optical_keys;
flat exposure need not equal science exposure. Each flat retains its own matched
flat-dark lineage. Origin and synthetic generator identity must
agree. There is no generic dark scaling or arbitrary nearest-master selection.
Ambiguity fails rather than silently choosing a candidate.

Flats are offset-corrected with their matched flat-dark and normalized. Mean is
the default; median and clipped mean use bootstrap variance with at least twelve
frames. The default minimum for mean is five. Low-response and invalid support
are masked. Calibration computes (raw - dark) / normalized_flat. The matched
dark already contains bias; do not subtract bias again.

An evidence-gated bias-only mode uses zero-exposure independent references for
science and flats. It requires a measured negligible-dark exposure limit and
evidence. Science and flat reference input sets must be disjoint because their
covariance is not propagated. Missing/incompatible masters prevent publication;
missing physical noise information can instead yield PARTIAL products.

See [methodology](../science/calibration-methodology.md) and
[scientific limitations](../science/assumptions-and-limitations.md).
