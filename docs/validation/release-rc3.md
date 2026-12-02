# OSP 0.1.0rc3 verification

Commissioning date: 2 December 2026 (IST). This is a release candidate.

## Platforms and workflows

| Check | Evidence |
| --- | --- |
| Windows | CPython 3.14.7 and the Windows ASTAP command-line executable (CLI 2026.11.01). |
| Linux | Ubuntu 26.04.1 LTS under WSL 2, x86-64, CPython 3.14.4. Native ASTAP CLI 2026.10.30 and Astrometry.net 0.98 executed inside Ubuntu. |
| macOS | The adapter handles PATH and the native ASTAP application layout. macOS was added to the GitHub Actions matrix. The live solver commissioning in this report covers Windows and Ubuntu. |
| Image-sized batch | A native Ubuntu run processed a 3,856 × 2,180 synthetic light with opt-in flat-scale covariance, built three masters, rejected the saturated flat, and verified the product and provenance. The 17 raw checksums matched. |
| Uncertainty coverage | In that batch, 8,405,448 pixels had finite uncertainties. The other 632 finite science pixels had zero measured temporal variance in the five quantized darks and their uncertainty was left undefined. The verifier confirmed the two pixel sets matched exactly. |
| Independent numerical comparisons | The flat-normalization regression reconstructs the matrix from an independently calculated Jacobian. The synthetic API smoke measured a normalized residual standard deviation of 1.021 and verified an injected controlled WCS against six held-out matches at 0.0402 arcsec RMS. Those numbers describe known-truth fixtures. |

## Copied observational sample

The sample comprised 13 full-size FITS from one acquisition night. It included
two 30-second red lights, six matching darks, and five 0.14538-second red flats.
The source files were opened read-only. Copies were hashed before and after
testing. Record-level paths and observation files stay in local commissioning
storage.

- **Real dark arithmetic.** Five selected darks were combined, with the sixth
  retained for a holdout. An independent row-wise NumPy calculation checked
  all 8,406,080 master pixels and their variance. The median of the holdout's
  tile medians after subtraction was 0 ADU. This measures that holdout, with no
  assertion about a wider temperature range or long-term stability.
- **Real ASTAP solving.** One of the two copied lights produced a candidate on
  Windows and Ubuntu with a scale of about 1.06655 arcsec/pixel, using a
  centroid raster that excluded the held-out stars. The other sampled light
  did not solve with the commissioned settings. Comparing the Ubuntu ASTAP
  candidate to Gaia DR3 yielded 79 inliers at 0.140 arcsec RMS. OSP kept
  this result `UNVERIFIED` because independence of the reference from
  ASTAP's D80 database was undocumented and the ASTAP run had no configured
  acceptance RMS limit.
- **Indexed native Astrometry.net.** Ubuntu Astrometry.net using Tycho-2
  indexes 4107–4109 solved the same copied light at approximately 1.067
  arcsec/pixel. It passed independent Gaia DR3 checks with 82 of 109
  held-out detections matched, 80 inliers, 0.244 arcsec RMS and 93.2%
  bounding-box coverage. This is evidence for one copied field.
- **Live reference handling.** The ESA endpoint returned an HTML page during
  the run. The explicitly selected Gaia@AIP mirror returned DR3 data. Tests
  exercise the mirror-specific VOUnit spelling and metadata annotation as
  well as the separate cache identity.
- **Real calibration gate.** The data inventory contained 30-, 60-, and
  120-second darks. Both copied lights stopped at calibration because a flat
  reference at the actual 0.14538-second flat exposure was missing. OSP built
  the compatible science dark and recorded each failure. The copied data
  lacked explicit unit and optical identity headers and measured gain and
  linearity evidence for the commissioning configuration. The operator
  assertions used to exercise matching were applied in YAML only.

## Scope and beta criteria

RC3 adds local ASTAP, filter aliases, the option to use Gaia@AIP, and
first-order flat-scale uncertainty with compact covariance factors. Existing
automatic calibration, QC and pixel-mask workflows remain available. The
optional mean-normalization model assumes independent flat pixels before
normalization. It describes only covariance induced by that scale. [Model details](../science/calibration-methodology.md#optional-mean-normalization-covariance)

The production gates for this instrument are matched flat-darks,
characterized gain and detector limits for the actual readout settings, and
reduction of an independently withheld real dataset. Native platform tests
establish execution, while real instrument controls establish whether the
outputs meet the intended science requirements. A beta decision should use
those results and hosted CI for the release commit.

| Requested area | RC3 scope and next evidence |
| --- | --- |
| Detector artifact flags | Existing measured saturation and bad-pixel masks and optional cosmic-ray candidates. L.A.Cosmic-style rejection, satellite and bleed trails, automatic defect discovery and interpolation need labeled or injected artifact controls. |
| Uncertainty and alignment | First-order shared flat-scale covariance factors. A stacking implementation needs resampling covariance and a model for calibration errors shared across exposures. |
| RGB photometry | Explicit filter aliases preserve grouping. Aperture and PSF flux products, Gaia XP transformations, and atmospheric extinction need characterized passbands and independent calibrated standards. |
| Time series and narrowband | Barycentric time correction, comparison-star ensembles, PSF-matched continuum subtraction and line-ratio error propagation need validation against timed or spectrophotometric standards. |
| Calibration library | Registered masters use validated compatibility rules. Matching across wider temperature or age ranges needs instrument stability evidence. |

There is no calendar date for beta from this sample alone. A new capture of
short capped references at the chosen flat exposures and a matching
characterization sequence will allow the real calibration gate to be repeated.
