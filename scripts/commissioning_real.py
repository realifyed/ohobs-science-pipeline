"""Read-only observational track for the commissioning runner."""

import csv
import json
import shutil
from collections import Counter

import numpy as np

from ohobs_pipeline.config import Config, load_config
from ohobs_pipeline.ingest import (
    FIELDS,
    REQUIRED_SETTINGS,
    inspect_frame,
    require_calibration_metadata,
)
from ohobs_pipeline.integrity import digest
from ohobs_pipeline.jobs import discover


def snapshot(root, output):
    hashes = {p.relative_to(root).as_posix(): digest(p) for p in discover(root)}
    output.write_text(json.dumps(hashes, indent=2) + "\n", encoding="utf-8")
    return hashes


def write_csv(path, rows):
    keys = dict.fromkeys(key for row in rows for key in row)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(keys))
        writer.writeheader()
        writer.writerows(rows)


def pixel_audit(frame):
    count = at_ceiling = at_peak = 0
    low, high = np.inf, -np.inf
    total = 0.0
    with frame.image() as image:
        for start in range(0, frame.shape[0], 128):
            tile = image.rows(start, min(start + 128, frame.shape[0]))
            finite = tile[np.isfinite(tile)]
            if not finite.size:
                continue
            count += finite.size
            total += float(finite.sum())
            at_ceiling += int(np.count_nonzero(finite == 65520))
            low = min(low, float(finite.min()))
            peak = float(finite.max())
            if peak > high:
                high, at_peak = peak, 0
            if peak == high:
                at_peak += int(np.count_nonzero(finite == high))
    nonfinite = int(np.prod(frame.shape)) - count
    return {
        "finite_pixels": count,
        "nonfinite_pixels": nonfinite,
        "minimum": low if count else None,
        "maximum": high if count else None,
        "mean": total / count if count else None,
        "count_65520": at_ceiling,
        "peak_fraction": at_peak / count if count else None,
        "fraction_65520": at_ceiling / count if count else None,
        "flat_screen_reject": frame.values["kind"] == "FLAT"
        and (not count or nonfinite > 0 or low == high or at_peak / count >= 0.99),
    }


def audit(run, data, hashes, config_path):
    config = load_config(config_path) if config_path else Config(node="E2E-OBSERVATORY")
    if config.synthetic_test:
        raise ValueError("real configuration must use observational mode")
    rows = []
    for name, checksum in hashes.items():
        row = {"path": name, "sha256": checksum, "readable": False}
        try:
            frame = inspect_frame(data / name, config)
            if frame.origin != "observational" or frame.sha256 != checksum:
                raise ValueError("input origin or checksum differs from observational snapshot")
            metadata = frame.values
            row.update(
                **metadata,
                shape=frame.shape,
                date_obs=frame.start,
                midpoint=frame.midpoint,
                raw_wcs=frame.wcs_status,
                target=frame.header.get("OBJECT"),
                telescope=frame.header.get("TELESCOP"),
                matching_headers={
                    key: frame.header.get(key)
                    for key in (*config.calibration.detector_keys, *config.calibration.optical_keys)
                },
                missing=[k for k in FIELDS if metadata[k] is None],
                aliases=frame.sources,
                date_minus_mjd_ms=frame.time_deltas_ms,
                **pixel_audit(frame),
                readable=True,
            )
            try:
                require_calibration_metadata(frame, config)
            except ValueError as exc:
                row["calibration_metadata_error"] = str(exc)
        except (ValueError, OSError) as exc:
            row["error"] = str(exc)
        rows.append(row)
    run.json("real/real-data-inventory.json", rows)
    write_csv(run.root / "real/real-data-inventory.csv", rows)
    audit_fields = ("path", "kind", "filter", "shape", "missing", "fraction_65520", "error")
    run.table("real/real-data-header-audit.html", "Observational FITS audit", audit_fields, rows)
    counts = Counter(row.get("kind") or "UNKNOWN" for row in rows)
    return rows, config, dict(counts)


def compare(a, b, config, *, exposure=False, optical=False):
    keys = (*REQUIRED_SETTINGS, "shape")
    reasons = [key for key in keys if a.get(key) != b.get(key)]
    if exposure and a.get("exposure") != b.get("exposure"):
        reasons.append("exposure")
    if exposure and (
        a.get("temp") is None
        or b.get("temp") is None
        or abs(a["temp"] - b["temp"]) > config.calibration.temperature_tolerance_c + 1e-12
    ):
        reasons.append("temperature")
    if optical:
        reasons.extend(
            key for key in ("filter", "optics") if not a.get(key) or a.get(key) != b.get(key)
        )
    extra = config.calibration.detector_keys + (config.calibration.optical_keys if optical else ())
    for key in extra:
        left, right = (row.get("matching_headers", {}).get(key) for row in (a, b))
        if left is None or right is None or left != right:
            reasons.append(f"header {key}")
    if error := b.get("calibration_metadata_error"):
        reasons.append(error)
    if b.get("flat_screen_reject"):
        reasons.append("severe code pile-up or invalid pixel distribution")
    return reasons


def readiness(run, rows, config):
    lights = [r for r in rows if r.get("kind") == "LIGHT"]
    darks = [r for r in rows if r.get("kind") == "DARK"]
    shorts = darks + [r for r in rows if r.get("kind") == "FLAT_DARK"]
    flats = [r for r in rows if r.get("kind") == "FLAT"]
    flat_dark_map = {
        flat["path"]: [
            {"path": dark["path"], "reasons": compare(flat, dark, config, exposure=True)}
            for dark in shorts
        ]
        for flat in flats
    }
    matrix = []
    for light in lights:
        dark_candidates = [
            {"path": dark["path"], "reasons": compare(light, dark, config, exposure=True)}
            for dark in darks
        ]
        candidates = [
            {
                "path": flat["path"],
                "filter": flat.get("filter"),
                "exposure": flat.get("exposure"),
                "temperature": flat.get("temp"),
                "reasons": compare(light, flat, config, optical=True),
                "flat_dark_candidates": flat_dark_map[flat["path"]],
            }
            for flat in flats
        ]
        reasons = []
        if sum(not d["reasons"] for d in dark_candidates) < config.calibration.min_frames:
            reasons.append("insufficient matching science darks")
        if not any(
            not f["reasons"]
            and sum(not s["reasons"] for s in f["flat_dark_candidates"])
            >= config.calibration.min_frames
            for f in candidates
        ):
            reasons.append("no eligible flats with a sufficient matching flat-dark set")
        if error := light.get("calibration_metadata_error"):
            reasons.append(error)
        matrix.append(
            {
                "path": light["path"],
                "filter": light.get("filter"),
                "can_reduce": not reasons,
                "required_dark": {
                    k: light.get(k) for k in (*REQUIRED_SETTINGS, "shape", "temp", "exposure")
                },
                "reasons": reasons,
                "dark_candidates": dark_candidates,
                "flat_candidates": candidates,
            }
        )
    run.json("real/calibration-readiness.json", matrix)
    return matrix


def astrometry(run, args, rows):
    """Use raw diagnostic CLI for a bounded representative sample."""

    config_file = run.root / "real/diagnostic.yaml"
    original = load_config(args.real_config).astrometry if args.real_config else None
    settings = original.model_dump(mode="json", exclude_none=True) if original else {}
    settings.update(fallback_enabled=False, timeout_s=45)
    online = settings.get("online", {})
    online.update(
        {
            "timeout_s": 120,
            "request_timeout_s": 15,
            "retries": 1,
            "upload_mode": "source_list",
            "max_concurrent_jobs": 1,
            "authorize_upload": False,
            "authorize_image_upload": False,
        }
    )
    settings["online"] = online
    gaia_settings = settings.get("gaia", {})
    gaia_settings.update(enabled=args.live_gaia, allow_network=args.live_gaia)
    settings["gaia"] = gaia_settings
    run.json(
        "real/diagnostic.yaml",
        {
            "node": "E2E-OBSERVATIONAL-DIAGNOSTIC",
            "work_dir": "work",
            "memory_mib": 1024,
            "quality": {"detection_smoothing_sigma_px": 3, "fit_radius": 12, "max_sources": 220},
            "astrometry": settings,
        },
    )
    common = ["--config", str(config_file)]
    samples = {}
    for row in rows:
        if row.get("kind") == "LIGHT" and row.get("midpoint"):
            samples.setdefault((row.get("target"), row.get("filter")), row["path"])
    ranked = []
    for i, name in enumerate(list(samples.values())[:4]):
        target = run.root / f"real/qc/field-{i}"
        run.command(
            f"raw-qc-{i}",
            [
                "-m",
                "ohobs_pipeline",
                "astrometry",
                "diagnose-raw",
                str(args.data_root / name),
                *common,
                "--output",
                str(target),
                "--sources-only",
            ],
        )
        info = json.loads((target / "validation.json").read_text(encoding="utf-8"))
        ranked.append((info["source_count"], name))
    run.record(
        "real image QC",
        "PASS" if ranked else "BLOCKED",
        [{"path": name, "sources": n} for n, name in ranked],
    )
    if not ranked:
        run.record("local astrometry", "BLOCKED", "no timed real light")
        run.record("online astrometry", "BLOCKED", "no timed real light")
        run.record("real Gaia verification", "BLOCKED", "no timed real light")
        return
    # Prefer an explicitly configured local backend. Otherwise try native and loopback HTTP.
    local = (
        original.backend
        if original and original.backend in {"astrometry_net", "ansvr", "ansvr_http", "local"}
        else None
    )
    choices = (
        [local]
        if local
        else (["astrometry_net"] if shutil.which("solve-field") else []) + ["local"]
    )
    if not local and not shutil.which("solve-field"):
        run.record("native local solver", "BLOCKED", "solve-field executable is absent from PATH")
    selected = max(ranked)[1]
    local_wcs = online_wcs = False
    for backend in choices:
        probe = run.command(
            f"probe-{backend}",
            ["-m", "ohobs_pipeline", "astrometry", "probe", *common, "--backend", backend],
            required=False,
        )
        if not probe:
            continue
        local_wcs = solve(run, args.data_root / selected, common, backend)
        break
    run.record(
        "local astrometry",
        "PASS" if local_wcs else "BLOCKED",
        "real candidate produced"
        if local_wcs
        else "no usable real candidate; see probe and solve logs",
    )
    if not args.live_astrometry:
        run.record("online astrometry", "SKIPPED", "Nova upload was not authorized")
    elif not run.has_key:
        run.record("online astrometry", "BLOCKED", "OSP_ASTROMETRY_API_KEY is absent")
    else:
        online_wcs = solve(run, args.data_root / selected, common, "online")
        run.record(
            "online astrometry", "PASS" if online_wcs else "BLOCKED", "see online solve diagnostics"
        )
    reports = []
    for path in (run.root / "real/astrometry").glob("*/validation.json"):
        result = json.loads(path.read_text(encoding="utf-8"))
        reports.append(
            {k: result.get(k) for k in ("backend", "status", "reference_catalogue", "reasons")}
        )
    verified = any(row["status"] == "VERIFIED" for row in reports)
    run.record(
        "real Gaia verification",
        "PASS" if verified else "BLOCKED",
        reports or "no real candidate WCS",
    )


def solve(run, path, common, backend):
    output = run.root / "real/astrometry" / backend
    run.command(
        f"solve-{backend}",
        [
            "-m",
            "ohobs_pipeline",
            "astrometry",
            "diagnose-raw",
            str(path),
            *common,
            "--backend",
            backend,
            "--output",
            str(output),
            *(["--allow-online"] if backend == "online" else []),
        ],
        required=False,
    )
    return (output / "candidate.wcs").is_file()
