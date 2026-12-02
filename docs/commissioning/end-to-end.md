# End-to-end commissioning

From the repository root, prepare a development environment with both packages
and the optional diagnostics and resource-monitoring dependencies.

```sh
python -m pip install -e ".[dev,diagnostics,benchmark]" -e ./packages/osp-sim
```

On Windows PowerShell:

```powershell
.\scripts\run-e2e.ps1 -DataRoot path/to/observations -OutputRoot ./e2e-results -Seed 1234 -Workers 2
```

On Linux Bash:

```bash
bash scripts/run-e2e.sh --data-root path/to/observations --output-root ./e2e-results --seed 1234 --workers 2
```

The launchers use the repository virtual environment when available. To select
another installed environment, use `-Python` or set `OSP_E2E_PYTHON` for Bash.
You can invoke `python -m scripts.commissioning_e2e --help` from the checkout.
Pass `-RealConfig` or `--real-config` to use documented detector and solver
settings. Keep that configuration and all run outputs outside the observation
directory. Use one runner per output directory.

Each invocation creates a timestamped run. To resume an interrupted or failed
stage, pass `-Resume` or `--resume` and set the output argument to that exact
timestamped directory. Use the same data, seed, options and worker count.
Completed stages are reused, and partial synthetic results are archived before
a retry. Raw integrity is checked against the original saved hash inventory.
After a source change, start a fresh run to verify all stages against that code.

`-Offline` or `--offline` prevents package index access and live astronomy
requests. Supply a pre-populated `-Wheelhouse` or `--wheelhouse` with the build
backend and the required runtime, diagnostic and transitive wheels for this
Python/platform. The default run may download packaging dependencies. It can
probe a local solver and run the offline protocol tests.

Use `-LiveGaia` or `--live-gaia` for the public Gaia cache test and for a Gaia
query if a real WCS candidate is obtained. Use `-LiveAstrometry` or
`--live-astrometry` to authorize one real centroid-list submission to Nova. Set
`OSP_ASTROMETRY_API_KEY` in the invoking process before that run. This can expose
observed field coordinates to the service. The runner uses bounded timeouts and
never authorizes image uploads. Set an independent catalogue policy and RMS
limit in the supplied YAML to evaluate whether an actual WCS can be accepted.

The real track keeps FITS inputs read-only. It records exact filter labels, header
aliases, malformed or missing metadata, candidate matches, representative raw QC
and actual solve outcomes. The flat screen flags nonfinite values, constant planes
and peak occupancy of at least 99%. This is a diagnostic for severe pile-up and
does not estimate the physical saturation threshold. Real calibration requires
compatible measured dark and flat-dark frames and operator qualification.

The synthetic track builds separate flats for two filters and independent
samples of dark, flat-dark and bias frames. Both filters share seeded detector
and sky truth with separate Poisson and read-noise realizations. Simulated gain,
saturation and defect coordinates are properties of the simulator. The runner
compares science and variance against independently reconstructed arrays, checks
pixel flags, tests the independent photon expectation model, and validates an
injected WCS with held-out sources. It also crashes an isolated dispatcher and
worker, then compares the recovered science, variance and masks against a clean
reduction. `--full-resolution` or `-FullResolution` enables the existing
2180 × 3856 recovery benchmark if at least 4 GiB of RAM and disk are available.

Open `reports/summary.html` in the timestamped run. `summary.json`, `summary.md`,
`test-matrix.csv`, `command-log.txt` and the nested software transcript contain
results, exit codes and evidence. Read `checksums/raw-sha256-before.txt` and
`raw-sha256-after.txt` for the source audit and `checksums/outputs.json` for the
run manifest. These outputs can contain observing names, per-frame metadata or
sky coordinates and are intended for local review. The runner returns 0 when
there is no FAIL, 1 when a check fails, 2 for CLI usage errors and 130 on keyboard
interruption. Review BLOCKED, SKIPPED and NOT TESTED separately from PASS.
