"""Practical extrapolation is explicit, approximate, and confined to its own products."""

import json

import numpy as np
import pytest
import yaml
from astropy.io import fits
from conftest import frame_file

from ohobs_pipeline.config import load_config
from ohobs_pipeline.integrity import digest
from ohobs_pipeline.jobs import create_job
from ohobs_pipeline.masters import CalibrationError, flat_dependencies, load_master
from ohobs_pipeline.pipeline import reduce_exposure
from ohobs_pipeline.products import validate_product


def _night(path):
    y, x = np.indices((40, 48))
    electronic = 700 + 3 * (x % 7) + 2 * (y % 9)
    current = 0.55 + 0.07 * (x % 11)
    response = 1 + (x % 3 - 1) / 10
    raw = path / "raw"

    def capped(t):
        return electronic + current * t

    def image(name, data, role, exposure):
        return frame_file(raw / (name + ".fits"), data, role, exposure, READOUTM="Linearity HDR")

    for t in (30, 60, 120):
        for n in range(3):
            image(f"dark-{t}-{n}", capped(t) + n - 1, "DARK", t)
    for t, dose in ((0.25, 5000), (0.5, 7000), (0.75, 11000)):
        image(f"flat-{t}", capped(t) + response * dose, "FLAT", t)
    bad = image("flat-constant", np.full(electronic.shape, 65535.0), "FLAT", 0.75)
    light = image("light", capped(30) + response * 800, "LIGHT", 30)
    cfg = path / "observatory.yaml"
    return raw, light, bad, cfg, response


def _config(path, strategy=None):
    options = {
        "node": "practical-fixture",
        "memory_mib": 128,
        "calibration": {"min_frames": 3},
        "astrometry": {"executable": "nonexistent-osp-test-solver"},
    }
    if strategy is not None:
        options["calibration"]["flat_strategy"] = strategy
    path.write_text(yaml.safe_dump(options), encoding="utf-8")
    return load_config(path)


def test_practical_mixed_exposures_shared_darks_and_provenance(tmp_path):
    raw, light, bad, cfg, response = _night(tmp_path)
    before = {p: digest(p) for p in raw.glob("*.fits")}
    strict = _config(cfg)
    assert create_job(raw, cfg)["counts"] == {"FAILED": 1}
    config = _config(cfg, "practical")
    job = create_job(raw, cfg)
    assert job["counts"] == {"PARTIAL": 1}
    choice = job["calibration"]["exposures"][str(light)]
    assert choice["calibration_validation"] == "UNVALIDATED"
    assert len(choice["flat_offsets"]) == 3
    assert choice["dark"] in choice["flat_offsets"]
    assert job["calibration"]["frames"][str(bad)]["status"] == "REJECTED"
    flat = load_master(config, choice["flat"])
    with pytest.raises(CalibrationError, match="detector-aware"):
        flat_dependencies(flat, strict)
    with pytest.raises(CalibrationError, match="explicitly enabled practical"):
        flat_dependencies(flat, _config(cfg, "auto"))
    with flat.images() as images:
        np.testing.assert_allclose(images["DATA"].rows(0, response.shape[0]), response, atol=1e-14)
    definition = flat.manifest["definition"]
    assert all(r["extrapolated"] for r in definition["flat_offsets"].values())
    (fit,) = definition["practical_models"].values()
    estimated = fit["measurements"]
    assert estimated["effective_dark_slope_estimate_per_s"] > 0
    assert estimated["independently_measured_read_noise"] is None
    (outcome,) = job["frames"]
    science = config.work_dir / "products" / outcome["outcome"]["id"] / "science.fits"
    assert validate_product(science)["calibration_validation"] == "UNVALIDATED"
    with fits.open(science) as hdus:
        assert hdus[0].header["CALVALID"] == "UNVALIDATED"
        assert hdus[0].header["ERRSTAT"] == "UNAVAILABLE"
        np.testing.assert_allclose(hdus["SCI"].data, 800, atol=1e-9)
        assert not np.any(np.isfinite(hdus["ERR"].data))
    provenance = json.loads(science.with_name("provenance.json").read_text(encoding="utf-8"))
    for sidecar in ("qc.json", "astrometry.json"):
        report = json.loads(science.with_name(sidecar).read_text(encoding="utf-8"))
        assert report["calibration_validation"] == "UNVALIDATED"
    assert provenance["algorithms"]["calibration"] == "practical-unvalidated-flat-v1"
    with pytest.raises(CalibrationError, match="explicitly enabled practical"):
        reduce_exposure(light, load_config(cfg), dark_id=choice["dark"], flat_id=flat.id)
    assert {p: digest(p) for p in before} == before


def test_practical_requires_three_compatible_exposures(tmp_path):
    raw, light, _, cfg, _ = _night(tmp_path)
    for file in raw.glob("dark-60-*.fits"):
        file.unlink()
    _config(cfg, "practical")
    job = create_job(raw, cfg)
    assert job["counts"] == {"FAILED": 1}
    assert (
        "three compatible capped exposure levels"
        in job["calibration"]["exposures"][str(light)]["reason"]
    )
