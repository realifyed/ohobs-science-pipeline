"""Synthetic integration and independent numerical checks."""

import json
import shutil
import sys
import threading
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
from astropy.io import fits
from astropy.table import Table
from ohobs_sim.generator import Simulation, generate_dataset

from ohobs_pipeline import jobs
from ohobs_pipeline.config import load_config
from ohobs_pipeline.dq import DQ
from ohobs_pipeline.ingest import inspect_frame
from ohobs_pipeline.integrity import digest
from ohobs_pipeline.masters import build_master, compatible
from ohobs_pipeline.origin import OriginError, stamp_origin
from ohobs_pipeline.pipeline import reduce_exposure
from ohobs_pipeline.products import read_calibrated, validate_product
from ohobs_pipeline.reporting import batch_report, exposure_report, write_html_report


def rejected(call, *, contains=None, error=ValueError):
    try:
        call()
    except error as exc:
        if contains is not None and contains not in str(exc):
            raise AssertionError(f"unexpected refusal: {exc}") from exc
        return str(exc)
    raise AssertionError("unsafe operation was accepted")


def stack(root, group):
    return np.stack([fits.getdata(p).astype(float) for p in sorted((root / group).glob("*.fits"))])


def master_comparison(root, masters, gain):
    d, s = (stack(root, group) for group in ("dark", "flat_dark"))
    dark, short = d.mean(axis=0), s.mean(axis=0)
    response = fits.getdata(root / "truth.fits", "RESPONSE")
    rate = fits.getdata(root / "truth.fits", "DARKRATE")
    offset = 900 + 3 * np.sin(2 * np.pi * np.arange(dark.shape[0]) / dark.shape[0])[:, None]
    result = {"dark_truth_rms_adu": float(np.std(dark - offset - rate * 120 / gain))}
    for group, target in (("dark", dark), ("flat_dark", short)):
        np.testing.assert_allclose(
            fits.getdata(masters[group].directory / "master.fits", "DATA"), target
        )
    flat_models = {}
    for group in ("flat", "flat_secondary"):
        samples = stack(root, group)
        unscaled = samples.mean(axis=0) - short
        norm = np.median(unscaled)
        flat = unscaled / norm
        variance = (
            samples.var(axis=0, ddof=1) / len(samples) + s.var(axis=0, ddof=1) / len(s)
        ) / norm**2
        for extension, expected in (("DATA", flat), ("VAR", variance)):
            np.testing.assert_allclose(
                fits.getdata(masters[group].directory / "master.fits", extension), expected
            )
        flat_models[group] = (flat, variance)
        result[group] = {
            "normalization": float(norm),
            "response_truth_rms": float(
                np.sqrt(np.mean((flat - response / np.median(response)) ** 2))
            ),
        }
    return dark, d.var(axis=0, ddof=1), len(d), flat_models, result


def compare_product(root, path, product, gain, reference, expectation=None):
    dark, temporal, n, flats, _ = reference
    image = read_calibrated(product)
    raw = fits.getdata(path).astype(float)
    flat, flat_var = flats["flat_secondary" if path.name == "light-secondary.fits" else "flat"]
    numerator = raw - dark
    signal = np.maximum(numerator, 0) if expectation is None else expectation
    science = numerator / flat
    variance = (
        signal / gain
        + temporal * (1 + 1 / n)
        + (signal / flat if expectation is not None else science) ** 2 * flat_var
    ) / flat**2
    np.testing.assert_allclose(image.science, science, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(image.variance, variance, rtol=1e-12, atol=1e-12)
    assert not image.dq.any()
    validate_product(product)
    with fits.open(product) as hdus:
        assert [h.name for h in hdus] == ["PRIMARY", "SCI", "ERR", "DQ"]
        assert hdus["SCI"].header["BUNIT"] == hdus["ERR"].header["BUNIT"] == "adu"
        assert hdus[0].header["OBS_ID"] == digest(path)
        assert hdus[0].header["SIMULATE"] and hdus[0].header["OSPVER"]
    response = fits.getdata(root / "truth.fits", "RESPONSE")
    normalized_response = np.median(response)
    residual = image.science - fits.getdata(root / "truth.fits") * normalized_response / gain
    z = residual / np.sqrt(image.variance)
    report = exposure_report(product)
    assert report["integrity"] == "VERIFIED"
    truth = Table.read(root / "truth.ecsv")
    xy = np.column_stack((truth["x"], truth["y"]))
    xy_fit = np.array([(s["x"], s["y"]) for s in report["quality"]["sources"]])
    assert len(xy_fit) > 0
    yy, xx = np.indices(residual.shape)
    flux_error = []
    for source in truth:
        aperture = (xx - source["x"]) ** 2 + (yy - source["y"]) ** 2 <= 16
        flux_error.append(
            float(residual[aperture].sum() / (source["flux_e"] * normalized_response / gain))
        )
    return {
        "input": path.name,
        "product": str(product),
        "qc": report["quality"]["status"],
        "mean_error_adu": float(residual.mean()),
        "median_error_adu": float(np.median(residual)),
        "rms_error_adu": float(np.sqrt(np.mean(residual**2))),
        "max_error_adu": float(np.abs(residual).max()),
        "centroid_median_px": float(
            np.median(np.linalg.norm(xy_fit[:, None] - xy[None], axis=2).min(axis=1))
        ),
        "median_aperture_fractional_error": float(np.median(flux_error)),
        "normalized_sd": float(z.std()),
        "coverage_1sigma": float(np.mean(np.abs(z) <= 1)),
        "coverage_1_96sigma": float(np.mean(np.abs(z) <= 1.96)),
        "background": report["quality"]["background"],
        "background_rms": report["quality"]["background_rms"],
        "fwhm_px": report["quality"]["fwhm_px"],
        "ellipticity": report["quality"]["ellipticity"],
    }


def origin_checks(run, args, root, config_path, config, sets, masters):
    light = sets["light"][0]
    bad = run.root / "synthetic/origin"
    bad.mkdir()
    rows = json.loads((run.root / "real/real-data-inventory.json").read_text(encoding="utf-8"))
    actual = next((r for r in rows if r.get("kind") == "LIGHT"), None)
    real_flat = next((r for r in rows if r.get("kind") == "FLAT"), None)
    if actual is None or real_flat is None:
        run.record("cross-origin safety", "BLOCKED", "requires actual observational light and flat")
        return
    real_light = args.data_root / actual["path"]
    observational = config.model_copy(
        update={
            "synthetic_test": False,
            "detector": type(config.detector).model_validate({}),
            # Assertions used only for dry-run origin guards. Never used for calibration.
            "overrides": {"unit": "adu", "optics": "origin-guard-only", "roi_x": 0, "roi_y": 0},
        }
    )
    decisions = {
        "synthetic dark with real light": rejected(
            lambda: reduce_exposure(
                real_light, observational, dark_id=masters["dark"].id, dry_run=True
            ),
            contains="compatible DARK",
        ),
        "mixed master": rejected(
            lambda: build_master(
                [*sets["flat"][:-1], args.data_root / real_flat["path"]],
                observational.model_copy(update={"synthetic_test": True}),
            ),
            error=OriginError,
        ),
        "missing authorization": rejected(
            lambda: reduce_exposure(light, observational, dry_run=True), error=OriginError
        ),
    }
    # Isolate the flat selector so a missing real dark cannot mask this guard.
    from ohobs_pipeline.masters import select_master

    matched = inspect_frame(light, config)
    for kind, key in (("DARK", "dark"), ("FLAT", "flat")):
        assert compatible(masters[key], matched, config, kind)
        assert not compatible(masters[key], replace(matched, origin="observational"), config, kind)

    decisions["synthetic flat with real light"] = rejected(
        lambda: select_master(
            inspect_frame(real_light, observational), observational, "FLAT", masters["flat"].id
        ),
        contains="compatible FLAT",
    )
    mixed = bad / "mixed"
    mixed.mkdir()
    shutil.copyfile(light, mixed / "synthetic.fits")
    real_copy = mixed / "real.fits"
    shutil.copyfile(real_light, real_copy)
    try:
        decisions["mixed batch"] = rejected(
            lambda: jobs.create_job(mixed, config_path, dry_run=True),
            contains="mixed data origins",
            error=OriginError,
        )
    finally:
        real_copy.unlink()
    for case in ("incomplete", "contradictory"):
        output = bad / f"{case}.fits"
        with fits.open(light) as hdus:
            if case == "incomplete":
                del hdus[0].header["SIMGEN"]
            else:
                hdus[0].header["SIMULATE"] = False
            hdus.writeto(output, checksum=True)
        decisions[case] = rejected(lambda path=output: inspect_frame(path), error=OriginError)
    run.json("synthetic/origin-refusals.json", decisions)
    run.record("cross-origin safety", "PASS", list(decisions))


def synthetic(run, args):
    root = run.root / "synthetic/generated-data"
    parameters = Simulation(seed=args.seed, lights=12, masters=12)
    receipt = generate_dataset(root, parameters, adversarial=True, second_filter=True)
    assert all(digest(root / p) == h for p, h in receipt["checksums"].items())
    config_path = root / "e2e.yaml"
    settings = json.loads((root / "simulation.yaml").read_text(encoding="utf-8"))
    settings.update(workers=args.workers, memory_mib=128 * args.workers)
    run.json("synthetic/generated-data/e2e.yaml", settings)
    config = load_config(config_path)
    groups = ("bias", "dark", "flat_dark", "flat", "flat_secondary", "light")
    sets = {g: sorted((root / g).glob("*.fits")) for g in groups}
    expected = dict(
        zip(groups, ("BIAS", "DARK", "FLAT_DARK", "FLAT", "FLAT", "LIGHT"), strict=True)
    )
    for group, paths in sets.items():
        frames = [inspect_frame(path, config) for path in paths]
        assert all(
            f.values["kind"] == expected[group] and f.origin != "observational" for f in frames
        )
    masters = {g: build_master(sets[g], config) for g in ("bias", "dark", "flat_dark")}
    for group in ("flat", "flat_secondary"):
        masters[group] = build_master(sets[group], config, flat_dark_id=masters["flat_dark"].id)
    light2 = inspect_frame(root / "light/light-secondary.fits", config)
    assert compatible(masters["dark"], light2, config, "DARK")
    assert not compatible(masters["flat"], light2, config, "FLAT")
    assert compatible(masters["flat_secondary"], light2, config, "FLAT")
    robust = config.model_copy(
        update={
            "calibration": type(config.calibration)(method="clipped_mean", min_frames=12),
            "work_dir": root / "robust-work",
        }
    )
    robust_dark = build_master(sets["dark"], robust)
    assert robust_dark.manifest["statistics"]["rejected_samples"] > 0
    faults = root / "faults"
    decisions = {
        "clipped flat": rejected(
            lambda: build_master(
                [*sets["flat"][:-1], faults / "saturated-flat.fits"],
                config,
                flat_dark_id=masters["flat_dark"].id,
            ),
            contains="constant or wholly masked",
        )
    }
    for name in ("wrong-exposure-dark.fits", "wrong-temperature-dark.fits"):
        bad = inspect_frame(faults / name, config)
        assert not compatible(masters["dark"], bad, config, "DARK")
        decisions[name] = "incompatible"
    # Check the rejection of an otherwise valid, unknown frame type.
    unknown = run.root / "synthetic/unknown.fits"
    with fits.open(sets["light"][0]) as hdus:
        hdus[0].header["IMAGETYP"] = "Unsupported"
        hdus.writeto(unknown, checksum=True)
    decisions["unknown type"] = rejected(
        lambda: inspect_frame(unknown), contains="unrecognized frame type"
    )
    run.json("synthetic/matching.json", decisions)
    run.record("synthetic frames and masters", "PASS", {g: len(p) for g, p in sets.items()})
    reference = master_comparison(root, masters, parameters.gain)
    comparison = []
    for path in (sets["light"][0], root / "light/light-secondary.fits"):
        reduced = reduce_exposure(path, config)
        assert reduced["state"] == "PARTIAL"
        product = Path(reduced["path"])
        comparison.append(compare_product(root, path, product, parameters.gain, reference))
        repeat = reduce_exposure(path, config)
        assert repeat["id"] == reduced["id"] and repeat["reused"]
        write_html_report(run.root / f"synthetic/{path.stem}.html", exposure_report(product))
    raw = sets["light"][0]
    model = run.root / "synthetic/expectation.fits"
    expected_signal = (
        fits.getdata(root / "truth.fits")
        * fits.getdata(root / "truth.fits", "RESPONSE")
        / parameters.gain
    )
    header = fits.Header({"BUNIT": "adu", "OBS_ID": digest(raw), "OSSIGNAL": "INDEPENDENT"})
    stamp_origin(header, (receipt["generator"]["id"], receipt["generator"]["version"]))
    fits.PrimaryHDU(expected_signal, header).writeto(model, checksum=True)
    extra = config.model_copy(
        update={
            "photon_expectation": model,
            "photon_expectation_evidence": "independent seeded simulator truth",
        }
    )
    product = Path(reduce_exposure(raw, extra)["path"])
    comparison.append(
        compare_product(root, raw, product, parameters.gain, reference, expected_signal)
    )
    assert not np.array_equal(
        read_calibrated(product).variance, read_calibrated(Path(comparison[0]["product"])).variance
    )
    corrupt = run.root / "synthetic/corrupted.fits"
    original = product.read_bytes()
    damaged = bytearray(original)
    damaged[-1] ^= 1
    corrupt.write_bytes(damaged)
    corruption = rejected(lambda: validate_product(corrupt, provenance=False), contains="checksum")
    run.json(
        "synthetic/comparisons.json",
        {"masters": reference[-1], "products": comparison, "corruption": corruption},
    )
    run.record(
        "synthetic SCI ERR DQ and QC",
        "PASS",
        "two filters, independent array arithmetic and photon expectation",
    )
    origin_checks(run, args, root, config_path, config, sets, masters)
    defects(run, args.seed)
    batch(run, root, config_path, config, sets["light"])
    assert all(digest(root / p) == h for p, h in receipt["checksums"].items())


def defects(run, seed):
    root = run.root / "synthetic/defects"
    generate_dataset(root, Simulation(seed=seed, profile="defects", lights=1))
    config = load_config(root / "simulation.yaml")
    short = build_master(sorted((root / "flat_dark").glob("*.fits")), config)
    build_master(sorted((root / "dark").glob("*.fits")), config)
    build_master(sorted((root / "flat").glob("*.fits")), config, flat_dark_id=short.id)
    raw = root / "light/light-00000.fits"
    image = read_calibrated(Path(reduce_exposure(raw, config)["path"]))
    assert image.dq[7, 8] & DQ.DEAD_PIXEL and image.dq[8, 7] & DQ.HOT_PIXEL
    clipped = fits.getdata(raw) >= config.detector.saturation
    assert clipped.any() and np.all(image.dq[clipped] & DQ.SATURATED)
    assert np.isnan(image.science[clipped]).all() and np.isnan(image.variance[clipped]).all()
    run.record("synthetic defects and saturation", "PASS", {"saturated_pixels": int(clipped.sum())})


def batch(run, root, config_path, config, lights):
    from benchmarks.batch_commission import timed_job

    sample = run.root / "synthetic/small-batch"
    sample.mkdir()
    for path in lights[:3]:
        shutil.copyfile(path, sample / path.name)
    small = timed_job(sample, config_path)
    assert small["counts"] == {"PARTIAL": 3}
    clean = timed_job(root / "light", config_path)
    assert clean["counts"] == {"PARTIAL": len(lights)}
    # Exit the isolated commissioning dispatcher after its durable VALIDATING claim.
    interrupted = """
import os, sys
from pathlib import Path
from unittest.mock import patch
from ohobs_pipeline import jobs
with patch.object(jobs, '_run_worker', side_effect=lambda *args: os._exit(28)):
    jobs.create_job(Path(sys.argv[1]), Path(sys.argv[2]), revision='interrupted')
"""
    run.command(
        "interrupted-dispatcher", ["-c", interrupted, str(sample), str(config_path)], expected=28
    )
    pending = jobs.create_job(sample, config_path, revision="interrupted", dry_run=True)["id"]
    assert jobs.job_info(config.work_dir, pending)["counts"].get("VALIDATING", 0) > 0
    resumed = jobs.run_job(config.work_dir, pending)
    assert resumed["counts"] == {"PARTIAL": 3}
    assert jobs.run_job(config.work_dir, pending) == resumed
    # Inject one worker's nonzero exit, without changing its inputs or job definition.
    original = jobs.subprocess.run
    lock = threading.Lock()
    injected = False

    def crash_once(command, **kwargs):
        nonlocal injected
        with lock:
            crash = not injected
            injected = True
        return original(
            [sys.executable, "-c", "import os; os._exit(29)"] if crash else command, **kwargs
        )

    with patch.object(jobs.subprocess, "run", crash_once):
        first = jobs.create_job(sample, config_path, revision="worker-failure")
    assert first["counts"] == {"FAILED": 1, "PARTIAL": 2}
    retried = jobs.run_job(config.work_dir, first["id"], retry=True)
    assert retried["counts"] == {"PARTIAL": 3}
    for frame, retry in zip(resumed["frames"], retried["frames"], strict=True):
        a = read_calibrated(Path(frame["outcome"]["path"]))
        b = read_calibrated(Path(retry["outcome"]["path"]))
        clean_product = Path(reduce_exposure(Path(frame["path"]), config)["path"])
        c = read_calibrated(clean_product)
        for name in ("science", "variance", "dq"):
            np.testing.assert_array_equal(getattr(a, name), getattr(b, name))
            np.testing.assert_array_equal(getattr(a, name), getattr(c, name))
    report = batch_report(config.work_dir, retried["id"])
    write_html_report(run.root / "synthetic/batch.html", report)
    events = [
        json.loads(line)
        for p in (config.work_dir / "events").glob("*.jsonl")
        for line in p.read_text(encoding="utf-8").splitlines()
    ]
    assert any(e.get("interrupted", 0) > 0 for e in events)
    assert any(e.get("retry_queued", 0) > 0 for e in events)
    run.json(
        "synthetic/batch-recovery.json",
        {
            "small": small,
            "moderate": clean,
            "before_retry": first,
            "after_retry": retried,
            "resumed": resumed,
            "events": len(events),
            "workers": config.workers,
            "per_worker_budget_mib": config.memory_mib // config.workers,
        },
    )
    run.record(
        "batch and recovery",
        "PASS",
        {"small": 3, "moderate": len(lights), "workers": config.workers},
    )
