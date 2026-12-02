# Batch processing and restart recovery

```sh
osp batch --input observations --config observatory.yaml
osp jobs list --config observatory.yaml
osp jobs inspect JOB_ID --config observatory.yaml --verify-products
osp jobs retry JOB_ID --config observatory.yaml
```

Put the raw lights, darks, flats and flat-darks in the input tree. A separate
`calibration_dir` is also supported. Batch discovery is recursive and skips the
configured work directory. The planner reads FITS frame types, screens
calibration frames, and builds or reuses the science dark, flat-dark and
normalized flat for each light. See [matching and screening](calibration.md).

Each eligible light runs in an isolated subprocess with a bounded worker count
and timeout. A light with insufficient calibration fails independently. A
light that fails image quality or plate solving retains its calibrated FITS,
pixel mask, and uncertainties when supported by the data. Any failed or
quarantined task gives the batch a nonzero exit code after the other tasks
finish.

The command returns the location of `work_dir/reports/JOB_ID.json`. This report
records calibration inputs and their measurements or rejection reasons, master
builds and reuse, the calibration decision per light, quality measurements and
the paths of published FITS products. The product directories contain the full
QC, astrometry and provenance records. Use `osp report --job JOB_ID --config
observatory.yaml --html batch.html` for a standalone report that also verifies
the products.

A dry run inspects available inputs and reports prospective master decisions.
Offset-dependent flat checks can remain pending until a matching reference is
built. Dry runs leave the registry, checkpoints and products untouched.

SQLite checkpoints and an advisory lock protect each job. Repeating a batch
with the same inputs resumes pending work and reuses completed products.
`osp jobs retry` re-runs failed tasks against the saved calibration decisions.
Start a new batch after adding or replacing raw calibration frames. Use
`--revision LABEL` to deliberately reprocess partial products, for example
after enabling a solver. `--dark ID` and `--flat ID` pin compatible references.
Use a separate configuration and workspace for synthetic tests.

Memory limits estimate algorithm arrays, not total process RSS. Leave headroom
for libraries and solver indexes. Events under work_dir/events record per-run
and job outcomes. See [recovery details](../installation/operations.md).
