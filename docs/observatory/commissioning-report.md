# OHOBS commissioning and acceptance

## Decision

**Conditional pass for controlled practical reduction and review.**
Use the current checkout for reprocessing this configuration, visual
inspection, and instrument and exposure diagnostics within the limits
below. Keep the public milestone at the `0.2.0` development series.
Published RC3 remains the historical release. No public release action
is part of this commissioning.

| Application | Decision | Evidence and limit |
| --- | --- | --- |
| Core stability on Windows and Ubuntu WSL | PASS | Full native Windows and WSL regressions, clean package installs, and complete sample workflows |
| Windows and Linux unattended observatory production | NOT VALIDATED | Controlled deployments are possible. Current working changes have no hosted matrix result or long-term operational record |
| Practical CMOS and astrophotography preprocessing | CONDITIONAL PASS | All 156 light products were integrity-checked. Their extrapolated calibration remains approximate |
| Strict scientific reduction of this night | FAIL | All lights were accounted for and refused at the flat-reference gate |
| Source detection and morphological review | CONDITIONAL PASS | QC is available. Review severe tracking flags and possible unresolved transient or cosmic-ray ambiguity before interpretation |
| Astrometry | CONDITIONAL PASS | A held-out Gaia field check supports that field. The batch's unverified candidates are diagnostic |
| Image stacking | NOT APPLICABLE | No WCS alignment or stacking workflow exists in this checkout |
| Stellar, differential and absolute photometry | NOT APPLICABLE | No science photometry workflow, standard magnitudes, Gaia XP passbands or light-curve products |
| Narrowband surface brightness and line ratios | NOT APPLICABLE | Filter-specific calibration exists. Continuum, absolute flux and line-ratio workflows are unavailable |
| Transient photometry and precision research | NOT VALIDATED | Unmeasured HDR response and missing independent calibration and photometric evidence |
| Stable public release | NOT VALIDATED | Exact package testing is local. Hosted confirmation and documented release scope remain gates |

The [independent audit](../validation/independent-audit.md) contains
per-component decisions, defects and regression outcomes, independent
numerical tests, Monte Carlo results, DQ experiments, platform tests,
astrometry, performance and full-night processing. The
[operating manual](operations-manual.md) covers installation, preflight,
quality review, resumption, archiving and maintenance.

## Instrument status

The read-only header inventory identifies the monochrome QHY miniCAM8M
with its Linearity HDR setting, 3856 × 2180 FITS images, and signed
16-bit storage with BZERO 32768. FITS storage precision does not identify
the sensor ADC mode. QHYCCD lists the Sony IMX585 and 2.9 µm pixels and
describes its high/low gain merge and digital HDR linearity correction.
Manufacturer figures describe the model family and do not calibrate this
particular unit. [QHYCCD miniCAM8 specifications](https://www.qhyccd.com/minicam8-imx585/)

Recorded gain, offset, binning, temperature and readout values are
acquisition metadata. The decoded signal is treated as ADU under the
observatory's explicit unit assumption. Long-dark intercept, slope,
temporal spread and spatial patterns can be estimated independently of
OSP's practical model. Photon-transfer gain, read noise in electrons,
saturation, true dark current, linearity, physical HDR response, passband
throughput and short-exposure error bounds remain unknown for this unit.
The generated commissioning profile is data evidence. It must not be
installed as a validated strict-mode detector profile.

## Product classes

| Class | Operational meaning |
| --- | --- |
| Experimental | Method evaluation, including cosmic-ray candidates and diagnostic WCS |
| Practical | FITS carry `CALVALID=UNVALIDATED`, `OSPSTATE=PARTIAL` and `ERRSTAT=UNAVAILABLE` when short additive extrapolation was used |
| Scientifically qualified | Requires evidence specific to the detector and measurement. A processing-state label alone does not confer qualification |
| Independently validated precision science | Requires independent physical and astronomical evidence and a documented uncertainty budget. This night has no products accepted in this class |

OSP checks explicit status on produced FITS and practical QC/astrometry
sidecars. A verified WCS is geometrical evidence. It does not promote
the calibration class or establish quantitative photometry. The
[uncertainty limitations](../science/assumptions-and-limitations.md)
describe the existing first-order and marginal models.
