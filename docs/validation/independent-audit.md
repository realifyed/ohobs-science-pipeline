# OSP independent audit

The audited baseline was the dirty working tree rooted at published
`v0.1.0rc3` commit `7f3756b`, with both the CMOS development work and
unpublished simulation and commissioning changes. Core identified itself
as `0.2.0.dev0`. The baseline status is in the local evidence workspace.
The audit used the [predeclared criteria](independent-audit-criteria.md).

## Capability and release-readiness matrix

| Capability | Evidence state | Boundary |
| --- | --- | --- |
| FITS classification, read-only ingestion, products and checksums | REAL-DATA TESTED | Explicit detector and optical metadata assumptions matter |
| Matched science dark and homogeneous matched flat | SYNTHETICALLY VALIDATED | Real science dark was constructed. This night lacks matched flat-darks |
| Strict mixed-exposure flats with independently qualified models | SYNTHETICALLY VALIDATED | No independent QHY HDR short-dark qualification |
| Practical CMOS extrapolation | REAL-DATA TESTED | Every affected result remains marked unvalidated and science ERR is undefined |
| Photon, temporal reference and dark/flat variance | SYNTHETICALLY VALIDATED | Conditional marginal calculation with a modeled or plug-in signal |
| Arithmetic mean flat covariance factors | SYNTHETICALLY VALIDATED | First-order normalization contribution only |
| Median scale and cross-exposure shared-master covariance | NOT IMPLEMENTED | Correlations matter in photometry and coaddition |
| Detector PTC and capped-sequence characterization | SOFTWARE VERIFIED | The observing night cannot establish gain, read noise, linearity or a signal-dependent HDR noise law |
| DQ assignment for missing and invalid pixels, measured saturation/nonlinearity and configured defects | SOFTWARE VERIFIED | Defect coordinates and limits must apply to the named detector |
| Isolated cosmic-ray candidate flag | EXPERIMENTAL | A pointlike transient can receive the same flag. Practical products lack the ERR required by this heuristic |
| Bleed, satellite and aircraft trail masks, automatic bad columns, interpolation | NOT IMPLEMENTED | EDGE and INTERPOLATED bit assignments alone do not implement a detector or correction |
| Exposure quality and PSF shape measurements | REAL-DATA TESTED | Internal source shape and quality metrics have no calibrated photometric interpretation |
| ASTAP candidate solving | REAL-DATA TESTED | Candidate status is independent of calibration status |
| Astrometry.net and Gaia DR3 WCS checks | REAL-DATA TESTED | The independent one-field result gives no instrument-wide astrometric certification |
| Online Nova and network failure handling | SOFTWARE VERIFIED | Tests include local HTTP fixtures. No live observation uploads were required |
| Exposure midpoint and time scale metadata | SOFTWARE VERIFIED | Barycentric timing and BJD_TDB are unavailable |
| Calibration registry, atomic publication and worker recovery | SOFTWARE VERIFIED | Content and input checks. No real volume-exhaustion or OS ACL campaign |
| WCS alignment, stacking, weighting, coverage and cross-filter stacking guards | NOT IMPLEMENTED | No public stacking entry point or covariance model for resampling |
| LRGBSHO aperture, forced, PSF and ensemble photometry | NOT IMPLEMENTED | Internal source measurements are used for QC and solving. No magnitude systems or flux exports |
| Gaia XP, passbands, transformations and extinction | NOT IMPLEMENTED | A Gaia DR3 astrometric TAP cache is a different feature |
| Differential time series, transit recovery and ECSV/CSV/FITS/Parquet light curves | NOT IMPLEMENTED | There is no time-series photometry product |
| PSF matching, continuum subtraction, surface brightness and line ratios | NOT IMPLEMENTED | No pure-emission or physical flux unit claims are supported |

The alias schema has six canonical names for R, G, B, Hα, [S II], [O III].
Luminance can be a FITS filter label for calibration grouping. There is no
canonical luminance alias or LRGBSHO photometry implementation. No
stacking or downstream photometry propagates the practical calibration
label because neither derived workflow exists.

## Defects, corrections and remaining risks

| Finding | Correction and evidence |
| --- | --- |
| Partial characterization settings could pass configuration validation and fail on first use | Require all operating keys and finite ordered temperatures. Regression covers an absent bound and textual NaN/infinity |
| Practical status was dropped from QC and astrometry sidecars and standalone CLI reports | Copy the explicit calibration label into those reports and version the derived product identity. Regression inspects both committed sidecars |
| Clean combined installation failed on both OSes | Simulator required Core `<0.2`, which excludes `0.2.0.dev0` under the resolver. Align the simulator development identity and update its requirement. Fresh combined install is the regression |
| FITS ingestion serialized times at Astropy's millisecond default | Retain supported fractional seconds and version the product identity. An independent 0.14538-second case checks the exact fractional start, midpoint and end. The QHY timestamps themselves still require independent clock validation |
| A positive infinity received measured saturation and nonlinearity bits in addition to NONFINITE | Gate physical detector thresholds on finite samples. The regression distinguishes an infinite input from a finite saturated pixel |
| Documentation implied fixed normalization was universal and the workflow boundaries were easy to misread | Document the arithmetic mean exception, practical limits, filter routing and absent downstream workflows |
| Impulse detector flags a truly unresolved transient | Preserve the advisory bit and pixel value. Physical event disambiguation requires additional evidence. Treat the algorithm as experimental |
| Short HDR extrapolation and astronomical photometric uncertainty remain unsupported scientifically | Retain the strict gates, undefined practical ERR and per-product provenance |

Hosted run [46890829034](https://github.com/realifyed/ohobs-science-pipeline/actions/runs/46890829034)
is historical RC3 evidence. Its job API reports 34 successful jobs,
including all 24 Windows and Ubuntu matrix jobs, and three cancelled
macOS jobs while the overall conclusion is failure.
The current Windows/Ubuntu workflow is local and has no hosted result
for these changes. The RC3 release and tag were left intact.

## Numerical and artifact findings

The independent harness used 200,000 Gaussian draws and direct division.
Empirical variance divided by the first-order reference was **0.995958**
and centered one-sigma coverage was **68.50%**. The independent matrix
Jacobian reproduced the reported mean-normalization marginal variances.
Direct nonlinear normalized samples gave an off-diagonal covariance
ratio of **1.003443**. These pass the controlled tolerances.

The separate Poisson-plus-Gaussian experiment gave **9.06% higher mean
reported variance** at zero signal and **70.92%** one-sigma coverage.
The known-signal experiment is therefore insufficient evidence for the
default low-count plug-in estimator. Shared calibration produced positive
cross-exposure covariance in the independent simulation. OSP does not
include that term in science products. Resampling, convolution, aperture
sums, PSF photometric flux uncertainty and line ratios lack corresponding
product implementations.

The isolated-cosmic scene detected one of one injected isolated cosmic
events. One identically sampled unresolved transient was also flagged.
A resolved star, extended Gaussian source and horizontal streak received
no candidate flag in that scene. The function left the science array
unchanged. This is a diagnostic scene, with no population sensitivity
or false-positive estimate. Existing regression fixtures cover known
saturation, configured defect maps, nonfinite values and invalid flats.
Bleed, satellite and aircraft completeness and interpolation flag retention
cannot be certified for the absent feature paths.

The deterministic detector fixture additionally verified an explicitly
configured bad column, hot and dead pixels, nonlinear and saturated pixels,
NaN and infinity, zero and NaN flat denominators and preservation of a
negative science signal. It flagged 11 pixels across the controlled scene.

## Astrometry and full-resolution performance

An independent repeat using the native Ubuntu Astrometry.net executable
and cached Gaia DR3 had **0.24365 arcsec RMS** on one copied raw field.
The full practical run used a local ASTAP candidate solve without an
independent Gaia reference, a separate test of execution and throughput.

The independent audit ran the existing 3856 × 2180 known-truth CMOS
experiment with mixed flat exposures, linear fit uncertainty, FITS
integrity and checkpoint recovery. This is a calibration experiment and
does not cover a seven-filter downstream workflow. A fresh Windows
3856 × 2180 benchmark with five input frames per calibration stack
recorded 836.25 MiB process peak RSS, 26.89 seconds for building the
three masters, 7.90 seconds for one reduction, and 0.91 seconds for
reusing the verified product. These measurements are machine-specific
and elapsed times include concurrent audit work. Full application RSS
can exceed its individual algorithm working-array budget.

## Local test and installation results

| Environment | Suite, including full-resolution case | Line coverage |
| --- | --- | --- |
| Native Windows, CPython 3.14.7 | 108 passed, 0 failed, 0 skipped, 452.10 s | 3987 / 4776 lines |
| Ubuntu WSL, CPython 3.14.4 | 108 passed, 0 failed, 0 skipped, 404.50 s | 3986 / 4776 lines |

Pytest emitted no warnings summary in either final run. Coverage is
line coverage of the instrumented Core and simulator process, excluding
uncollected child-process execution. Functional CLI tests and fresh wheel
smoke runs complement it. Ruff, formatting and mypy passed against the
working source.

Fresh Core-only and combined Core/Simulator wheel installs and functional
smokes passed on both platforms. The Core-only `osp plots` command
returned exit 1 with the documented diagnostics-extra message. The
documented interfaces were exercised through installed help, local smokes
and targeted tests. The audit did not execute live Nova uploads or a
physical ANSVR installation. Endpoint failure tests use local fixtures.

## Observational scope

Read-only inventory found 595 valid single-HDU FITS files of 3856 × 2180
pixels. Signed 16-bit storage uses BZERO 32768. BUNIT is absent. The
headers identify the monochrome QHY miniCAM8M in Linearity HDR mode.
There are 150 darks, 289 flats and 156 lights. Both full batch configurations
used the verified C: copies and documented run-local unit, optical, ROI
and 0.21 °C matching assumptions. The strict configuration kept validated
flat references mandatory, and rejected all 156 exposures at that gate.
It did not use extrapolation.

| Rerun | Result |
| --- | --- |
| Strict detector-aware | 156 rejected at flat calibration, zero science FITS, 100 capped samples used in science dark masters and 50 screened |
| Practical | 156 calibrated FITS, zero failed tasks, 150 darks and 289 flats used |
| Practical QC | 26 PASS and 130 FAIL. Every exposure was retained |
| Practical astrometry | 149 solved, unverified ASTAP candidates and 7 failures |

Every practical FITS and sidecar bundle passed independent verification
after reduction. All 156 retained the unvalidated calibration label in
the science FITS and derived QC and astrometry records. The science
uncertainty plane was undefined. Per-light reports carry input classification,
master IDs, strategy, pixel-level DQ counts, quality and astrometry states,
stack and photometry availability, and final outcomes or failure reasons.
The audit did not require further equipment captures.

The practical run wrote 23,642,109,197 bytes in the science product tree
and 2,290,612,287 bytes in the master tree. A two-second sampling monitor
attached after startup observed a peak summed process-tree RSS of 2.14 GiB
over 1681 seconds. Summed RSS can count shared pages more than once.

The before and after original SHA-256 content multisets are identical
across all 595 FITS, and all 595 copies retained their original path/hash
pairs. The original path manifest comparison identified 150 dark FITS
that moved into exposure-length subdirectories during the audit. Each
old and new path pairs by SHA-256. The exact original path-preservation
criterion therefore did not pass. No FITS content change was observed.
Reduction used only the verified C: copies, and the audit opened F:
read-only. The audit does not attribute the relocation to a process.

Measured gain, read noise, HDR response, saturation, linearity,
short-exposure electronics and any real-image flux and timing standards
remain outside this observing-night evidence. Numerical extrapolation
and complete FITS output are distinct from a physical calibration.

## Repeat the audit

Install Core and Simulation in a fresh environment, using the local sources
to ensure the resolver tests the development checkout. Run from the checkout.
Use the same commands on Windows and Ubuntu, with the environment flag
syntax for that shell.

```text
python -m pip install ".[dev,diagnostics,benchmark]" ./packages/osp-sim coverage
python -m pip check
python scripts/check_docs.py
python benchmarks/independent_release_audit.py
python benchmarks/uncertainty_commission.py
python -m coverage run --source=ohobs_pipeline,ohobs_sim -m pytest -ra
python -m coverage report -m
python -m build --wheel --outdir dist
python -m build --wheel packages/osp-sim --outdir dist
python scripts/check_wheel.py CORE_WHEEL NEW_CORE_SMOKE_DIRECTORY
python scripts/check_wheel.py CORE_WHEEL NEW_COMBINED_SMOKE_DIRECTORY --sim-wheel SIM_WHEEL
```

Set `OSP_FULL_RES_CMOS=1` before the suite to enable the full-resolution
detector case. The source suite collects via the ordinary project
configuration. Coverage tracks the pytest process and consequently
undercounts successful tests executed entirely in CLI child processes.
The wheel smoke creates its own clean environment and runs installed
entry points. CLI help is checked for every documented command. Live
solver permissions, server jobs, site catalogues and platform variants
are conditional operational dependencies.

For the OHOBS runs, the local sibling `osp-independent-audit` workspace
contains the exact YAML configurations, copied-data paths in the receipts,
before/after checksum scripts and machine-readable artifacts. Invoke
`osp batch COPIED_DIRECTORY --config strict.yaml` and the same command
with `practical.yaml`. Use a new output directory for a fresh run. Then
run `python audit_results.py AUDIT_DIRECTORY` and
`python audit_fits.py AUDIT_DIRECTORY after`. Run the latter with
`before` first to capture the independent inventory.

## Milestone

Keep this as Core `0.2.0` development work. Candidate release notes should
scope the milestone to FITS calibration, QC, astrometry and reporting, with
the practical mode explicitly experimental in scientific use. A supported
hosted matrix and a clean machine installation are release gates.
Physical QHY HDR calibration and any end-to-end precision-photometry,
stacking or narrowband claims require their own evidence and, where absent,
their own implementation.
