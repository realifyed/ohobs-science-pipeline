# CMOS calibration development verification

This report covers the Windows and Linux development checkout after RC3.
The numerical tests use generated detector data with known truth. The copied
OHOBS sample establishes what can be reduced with the available calibration
evidence for that night.

## Test matrix

| Environment | Source suite, with full-resolution case enabled | Test coverage |
| --- | --- | --- |
| Native Windows, CPython 3.14.7 | 101 passed in 365.95 s | Existing 92 tests and 9 new cases |
| Ubuntu 26.04.1 under WSL 2, CPython 3.14.4 | 101 passed in 323.90 s | Existing 92 tests and 9 new cases |

Separate builds of the `0.2.0.dev0` wheel installed successfully into
fresh Windows and Ubuntu environments outside the checkout. The installed
CLI reported the expected version, `pip check` passed, and the wheel-based
CMOS regression suite passed 8 tests on each platform. The full-resolution
case was exercised in the source suites above.

One pre-fix Windows run encountered a transient access-denied error when
publishing an existing simulator test's output. Atomic directory publication
now retries briefly on Windows sharing/access errors. The new regression
injects the observed error and verifies that the staged product is published
intact on retry.

The local `osp-cmos-validation` workspace holds the full
`pytest-windows-qualified.log` and `pytest-wsl-qualified.log` logs, the
wheel-build and install logs, and the checksummed wheel files.

Reproduce from the checkout with `OSP_FULL_RES_CMOS=1` and
`python -m pytest -q --durations=5`. In PowerShell set the variable with
`$env:OSP_FULL_RES_CMOS = '1'`. In Linux use
`export OSP_FULL_RES_CMOS=1`. Run with the optional OSP simulator
installed so its existing tests are collected. A fresh virtual environment
can install the wheel and run the small CMOS regression suite with
`python -m pytest -q -o pythonpath= /path/to/checkout/tests/test_detector_aware.py`.
See [installation from source](../installation/from-source.md).

## Full-resolution synthetic validation

The test uses 3856 × 2180 images, a varying electronic offset, a spatially
varying dark rate with one hot pixel, and a known optical response. Two
withheld exposure levels are absent from the fit. The batch uses one flat
with a matched reference and two flats with 3- and 5-second modeled
references. It rejects an 8-second extrapolation. It normalizes the three
flats with different illumination doses, builds and hashes the science
masters, simulates an interrupted checkpoint and validates the resumed
FITS product and its provenance. All synthetic input checksums match.

The independent reference evaluates the uncentered least-squares design and
the conservative shared-reference bound, then computes science and error
from the fixture's known flat response and science-reference noise. The
following full-array results matched on both platforms.

| Check | Result |
| --- | --- |
| Pixels verified | 8,406,080 |
| Science maximum absolute difference from 5000 ADU | 0 ADU |
| Marginal uncertainty maximum absolute difference | 0 ADU |
| Flat maximum absolute response difference | 0 |
| Flat variance maximum absolute difference | \(6.24\times10^{-22}\) |
| Flagged pixels in the valid synthetic light | 0 |

A separate 50,000-draw Monte Carlo compares the analytical linear model
variance with independent uncentered regressions. It checks that variance
agrees within 2% and one-sigma coverage agrees with 68.27% within one
percentage point. This test isolates fitted-parameter covariance under
its synthetic assumptions.

## OHOBS observational validation

The source tree contained 595 FITS files. Read-only header inspection found
156 lights (126 at 30 s and 30 at 120 s), 150 darks (50 each at 30, 60 and
120 s), and 289 flats (40 R, 40 G, 46 B, 103 Hα and 60 [O III]). The flat
times run from 0.14538 to 7.99591 s. There are zero bias files or short capped
stacks. The headers identify `QHYminiCam8M`, `Linearity HDR` and gain/offset
settings `9/100`. The actual measured sensor temperatures span −10.0 to
−9.8 °C. FITS headers leave native pixel units, optical train ID and explicit
ROI origin unrecorded. The copied-data attempt supplied local configuration
assertions for those three fields and used no invented gain or linearity limit.

Thirteen previously copied files on C: match the originals by SHA-256.
The sample contains six 30-second darks, five 0.14538-second red flats and
two lights. Both Windows and WSL built or reused the science dark and
reported two flat calibration failures. An independent NumPy calculation
reproduced both real master darks' means and estimator variances at all
8,406,080 pixels from the six copied darks. The sample provides no evidence
to scale a 30-second dark or estimate a short reference. The measured
Linearity HDR mode also gates profile-based alternatives and scalar conversion
gain noise. No reduced real science FITS was committed by these attempts.
Native ASTAP on Windows and Ubuntu produced an unverified diagnostic WCS
candidate for one copied field. Ubuntu Astrometry.net verified the same
field independently against cached Gaia DR3 with 0.244 arcsec RMS.
The other field lacked enough usable sources in the attempted flows. These
measurements concern astrometry on the raw copies. Calibration and HDR noise
require the separate detector measurements below.

The before and after original manifests each cover all 595 files and are
byte-identical. Their SHA-256 is
`0f8389a98e9014e2a8f25ee7d39df6e48ac1368b5dd25d884a2f2a9e5e493c87`.
The two manifests and sampled hashes are stored in the local validation
workspace outside the repository because they contain observation filenames.
See the [acquisition plan](cmos-acquisition.md) for the missing short capped
frames and independent detector measurements.

## Implementation by file

| File | Responsibility |
| --- | --- |
| `detector_profile.py` | Strict evidence schema, exposure budget, device identity, FITS plane validation and per-pixel prediction |
| `dark_characterization.py` | Separate FITS sequences, tiled fit, residual maps, optical validation, diagnostics and atomic profile publication |
| `characterization.py` | Paired photon transfer, measured clipping/linearity diagnostics and HDR local slopes |
| `flat_offsets.py` | Matched and profile correction objects, science budget checks and provenance summaries |
| `automatic_calibration.py` | Per-flat strategy selection, planning, rejection reasons and master reuse |
| `masters.py` | Transitive dependency checks, individually normalized stack and uncertainty allowance |
| `calibration_screen.py` | Masked signal and regional illumination measurements |
| `reduction.py` | Science independence checks and gating of scalar HDR error estimates |
| `pipeline.py`, `products.py`, `jobs.py` | Strategy provenance, FITS metadata and checkpoint dependency verification |
| `integrity.py` | Bounded retry for transient Windows errors during atomic directory publication |
| `config.py`, `cli.py` | Opt-in workflow settings, profile paths and commands |
| `pyproject.toml`, `__init__.py` | Development distribution and runtime identity |
| `scripts/check_docs.py`, `docs/api/` | Generated runnable CLI reference and versioned JSON schemas |
| `tests/test_detector_aware.py` | Failure gates, interpolation, analytical validation, integrity and restart tests |
| `README.md`, `CHANGELOG.md`, `docs/index.md`, `docs/cli-reference.md`, `docs/user-guide/` | Version status, discovery, usage and uncertainty documentation |

## Release decision

The new calibration model, profile schema and scientific status belong in
the 0.2.0 development series. This checkout uses `0.2.0.dev0`. Before
designating a beta, commission a separate single-gain dataset with withheld
capped and flat sequences, and validate the HDR path against newly acquired
matched references. Before claiming precision photometry, measure the
HDR noise law and repeat stellar flux measurements using independent on-sky
data. Per-flat median normalization uncertainty and cross-exposure covariance
remain open. The published RC3 tag and release remain untouched.

Current profile generation rejects capped inputs with invalid pixels,
including pixels excluded by the configured device mask. This avoids
certifying the model over unmeasured detector regions. Temperature-dependent
fits require separate acquisitions and profiles at each operating point.
