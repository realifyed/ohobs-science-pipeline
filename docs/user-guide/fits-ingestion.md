# FITS discovery and metadata

`osp fits inspect observations/light.fits --config observatory.yaml` returns a
JSON manifest including SHA-256, shape, HDU, normalized metadata, metadata
sources, time fields, original header and raw WCS status. Inspection is read-only.
Batch discovery recursively finds .fits, .fit and .fts case-insensitively,
sorts entries and skips file and directory symlinks. Keep files still being
acquired or copied outside the input tree.

One uncompressed two-dimensional image plane is supported. Input checks include
FITS structure, scaling, available checksums and file-change detection.
Do not interpret successful inspection as calibration compatibility.

| Normalized override | FITS aliases, in priority order |
| --- | --- |
| camera | CAMERAID, INSTRUME |
| model | INSTRUME |
| readout | READOUTM, READMODE |
| gain, offset | GAIN, OFFSET |
| bin_x, bin_y | XBINNING/CCDXBIN, YBINNING/CCDYBIN |
| roi_x, roi_y | XORGSUBF, YORGSUBF |
| temp | CCD-TEMP, SENSORT |
| exposure | EXPTIME, EXPOSURE |
| filter, optics, unit | FILTER, OPTICID, BUNIT |
| kind | IMAGETYP, OBSTYPE |

Supported kind aliases normalize OBJECT/SCIENCE to LIGHT, ZERO to BIAS, and
DARK_FLAT/DARKFLAT/FLATDARK to FLAT_DARK. Units normalize to adu or electron.
Conflicting exposure aliases and contradictory repeated FILTER cards are rejected
unless resolved by an explicit metadata override. Filter names match exactly
by default. Use explicit case-insensitive aliases for the same physical filter:

```yaml
filter_aliases:
  Ha: NARROWBAND_HA
  H-alpha: NARROWBAND_HA
  H_Alpha: NARROWBAND_HA
  R: BROADBAND_R
  Red: BROADBAND_R
```

Canonical labels include `BROADBAND_R`, `BROADBAND_G`, `BROADBAND_B`,
`NARROWBAND_HA`, `NARROWBAND_SII`, and `NARROWBAND_OIII`. An alias
normalizes matching metadata and retains the original header in provenance.
Only combine labels for the same physical filter and optical configuration.
Calibration needs full acquisition
settings and appropriate temperature, exposure, optical and timing metadata.
Explicit overrides take precedence and retain observed header values in
provenance. They are operator assertions, not inferred measurements.
