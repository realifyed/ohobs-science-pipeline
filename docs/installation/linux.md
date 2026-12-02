# Linux installation (Bash)

The RC3 checks use native Linux Python under Ubuntu 26.04.1 LTS in WSL 2.
See the [RC3 verification report](../validation/release-rc3.md) for the
tested executables, observations and remaining science gates.

Use Python >=3.11 (the metadata floor), its venv module, pip and Git.
Run from the repository root:

```bash
git clone https://github.com/realifyed/ohobs-science-pipeline.git
cd ohobs-science-pipeline
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install .
osp --help
osp doctor
python -m pip check
python scripts/smoke_core.py scratch/linux-demo
```

Dependencies resolve from metadata. Use a Python/architecture combination
with NumPy, SciPy and Astropy wheels; compiling those dependencies requires
their upstream build prerequisites. Do not use sudo pip. If venv is missing,
install your distribution's Python venv component. Calibration and QC do not
need an external solver.

Install native Astrometry.net and suitable indexes following its
[upstream instructions](https://astrometry.net/doc/readme.html), then set
`astrometry.backend: astrometry_net` and `executable: solve-field`.
`backend_config` can point to its index configuration. Probe with
`osp astrometry probe --config observatory.yaml`. A help probe proves launch,
not indexed solving or independent verification.

`local` and `auto` refer to ANSVR-compatible HTTP, not native solve-field.
For ASTAP, use the native Linux command-line binary and its star database.
Configure its platform-specific executable and database paths in YAML. See
[astrometry](../user-guide/astrometry.md), [source installation](from-source.md)
and [troubleshooting](troubleshooting.md).
