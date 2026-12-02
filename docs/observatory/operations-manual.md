# OHOBS operations manual

These commands cover calibration, exposure QC, astrometric attempts,
validation and reporting. See the [acceptance decisions](commissioning-report.md)
for the scientific uses of the resulting FITS.

## Install and inspect

Create a clean Python virtual environment. On Windows use
`.venv\Scripts\python.exe` and on Linux use `.venv/bin/python`. Install
the matching local Core artifact and run the checks in that environment.

```text
python -m pip install PATH_TO_CORE_WHEEL
python -m pip check
osp version
osp doctor
osp config validate --config observatory.yaml
osp astrometry probe --config observatory.yaml
```

Install the diagnostics extra for plots or a separate solver and catalogue
for the chosen astrometry backend. Keep credentials and site-specific
catalogue configuration in the observatory's private config. This example
uses a local ASTAP executable. Configure and test an independent reference
if you need verified WCS. See the [astrometry guide](../user-guide/astrometry.md).

## Preflight and process

Keep original FITS read-only. Copy a night to a separate staging directory
and verify its hashes against the originals. Save the inventory directory
outside the raw tree. The inventory command scans FITS metadata and
sampled pixels, checks the path and content manifest again, and reports
available disk and an uncompressed science-plane estimate.

```text
python scripts/commission_detector.py ORIGINAL_FITS_DIR NEW_INVENTORY_DIR
osp batch VERIFIED_COPY_DIR --config observatory.yaml --dry-run
osp batch VERIFIED_COPY_DIR --config observatory.yaml
osp jobs inspect JOB_ID --config observatory.yaml --verify-products
osp report --job JOB_ID --config observatory.yaml --html batch.html
```

Use the [OHOBS practical example](../../configs/ohobs-practical.example.yaml)
only after reviewing its documented assumptions about the missing unit,
ROI and optical identity metadata. Its angular scale window, sensor mode
and thermal tolerance describe this observing setup. To require validated
references with mixed flat durations, set `flat_strategy: auto`, use a
new work directory and review the applicable temperature and measured
detector evidence. The batch dry-run uses the actual catalogue of available
inputs and masters. A planned step can still fail while materializing
new masters or screening pixels.

For the 156-light night, the practical run used about 26 GB for masters
and products. Allow additional capacity for input copies, logs and one
or more in-flight writes. Use at least 35 GB of free space for the work
tree on this scale of job, and separate capacity for the archived originals
and copies. Reduce concurrency if memory or storage contention is high.
The 4096 MiB example is a configured processing budget, not a host RAM
guarantee.

## Recover and archive

Retain the work directory, its SQLite job database, masters and original
job configuration when resuming after an interruption. Inspect the job
before retrying. Keep checksums and evidence copies in separate storage.

```text
osp jobs inspect JOB_ID --config observatory.yaml
osp jobs retry JOB_ID --config observatory.yaml
osp validate PATH_TO_SCIENCE_FITS
```

Archive the raw manifest, exact package hashes, environment lock or
dependency inventory, observatory config, master manifests, product
directories and batch receipt together. Include each FITS file's QC,
astrometry and provenance sidecars. Test restoration of a sample product
with `osp validate`. Record detector maintenance, optical changes and
reference catalogue versions before reusing masters for another session.
