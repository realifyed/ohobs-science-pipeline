"""Known-truth detector data; no camera specifications serve as measurements."""

import json
import os

import numpy as np
import pytest
import yaml
from astropy.io import fits
from conftest import frame_file, settings

from ohobs_pipeline.automatic_calibration import CalibrationPlanner, inventory
from ohobs_pipeline.config import Config
from ohobs_pipeline.dark_characterization import DarkSequence, characterize_dark
from ohobs_pipeline.detector_profile import DetectorProfile, ProfileError, load_profile, prediction
from ohobs_pipeline.ingest import inspect_frame
from ohobs_pipeline.integrity import digest
from ohobs_pipeline.jobs import connect, create_job, run_job
from ohobs_pipeline.masters import detector_key, flat_dependencies, load_master, optical_key
from ohobs_pipeline.products import validate_product


def _fixture(root, *, slope=2, quadratic=0, mode="single", bias=False, full=False):
    shape = (2180, 3856) if full else (28, 32)
    options = settings(root)
    options["workers"] = 1
    options["memory_mib"] = 1024 if full else 128
    options["astrometry"] = {"executable": "nonexistent-osp-test-solver"}
    options["detector"]["bad_pixels_yx"] = []
    options["detector"]["characterized_settings"]["readout"] = (
        "Linearity HDR" if mode == "hdr" else "Full"
    )
    options["synthetic_test"] = True
    options["calibration"] = {"min_frames": 3, "flat_strategy": "auto"}
    options["filter_aliases"] = {"ha": "NARROWBAND_HA"}
    config = Config.model_validate(options)
    x = np.arange(shape[1])[None, :]
    y = np.arange(shape[0])[:, None]
    electronic = (940 + (y % 7) * 2 + (x % 5)).astype(np.int16)
    rate = np.broadcast_to(slope * (1 + (x % 2)), shape).astype(np.int16)
    if slope:
        rate[5, 6] = 9
    illumination = np.broadcast_to(1 + (x % 5 - 2) / 100, shape)

    def raw(group, role, t, index, dose=0, noise=0, **headers):
        signal = electronic + rate * t + quadratic * t**2
        return frame_file(
            root / group / f"{role}-{t}-{index}.fits",
            np.rint(signal + dose * illumination + noise).astype(np.uint16),
            role,
            t,
            READOUTM=options["detector"]["characterized_settings"]["readout"],
            **{"DATE-OBS": "2024-07-02T00:00:00" if group == "hold" else "2024-07-01T00:00:00"},
            ORIGIN="OSP Synthetic Generator",
            SIMULATE=True,
            SIMGEN="cmos-test",
            SIMVER="1",
            **headers,
        )

    # All four acquisition sequences have distinct FITS content/timing. The
    # withheld 3 and 5 second levels are absent from the fit.
    train = [
        raw("fit", "BIAS" if t == 0 else "DARK", t, i, noise=2 * (i - 1))
        for t in ((0, 2, 4, 6) if bias else (1, 2, 4, 6))
        for i in range(3)
    ]
    hold = [raw("hold", "DARK", t, i, noise=i - 1) for t in (2, 3, 5, 6) for i in range(3)]
    validation = [raw("hold", "FLAT", t, 0, dose=10000) for t in (2, 3, 5, 6)]
    sequence = DarkSequence.model_validate(
        {
            "fit_darks": train,
            "withheld_darks": hold,
            "withheld_flats": validation,
            "representative_s": 2,
            "mode": mode,
            "mode_evidence": "known simulated readout",
            "hot_above_adu_per_s": 8,
            "budget": {
                "max_residual_adu": 0.03,
                "max_flat_fraction": 0.001,
                "min_flat_signal_adu": 5000,
                "max_exposure_gap_s": 2,
            },
        }
    )
    path = root / "detector-profile"
    characterize_dark(sequence, config, root, path)
    options["calibration"]["detector_profiles"] = [str(path)]
    config = Config.model_validate(options)
    return raw, path, config, options, electronic, rate, illumination


@pytest.mark.parametrize(
    "full",
    [
        False,
        pytest.param(
            True,
            marks=pytest.mark.skipif(
                os.environ.get("OSP_FULL_RES_CMOS") != "1",
                reason="explicit full-resolution validation",
            ),
        ),
    ],
)
def test_mixed_exposure_reduction_and_integrity(tmp_path, full):
    raw, path, config, options, electronic, rate, illumination = _fixture(tmp_path, full=full)
    profile = load_profile(path)
    evidence = profile.evidence
    assert evidence.validation["linear_dark"].passes(evidence.budget)
    assert not evidence.validation["short_dark"].passes(evidence.budget)
    with profile.images() as images:
        predicted, v = prediction(images, "linear_dark", 3 - evidence.fit_pivot_s, 0, 3)
    np.testing.assert_allclose(predicted, electronic[:3] + 3 * rate[:3], atol=1e-12)
    t = np.asarray(evidence.fit_exposures_s)
    w = 1 / len(t) + (3 - t.mean()) * (t - t.mean()) / np.sum((t - t.mean()) ** 2)
    np.testing.assert_allclose(v, np.dot(w, w) * 4 / 3, atol=1e-12)
    assert evidence.measurements["hot_pixel_count"] == 1
    source = tmp_path / "batch"
    light = raw("batch", "LIGHT", 30, 0, dose=5000)
    for i in range(3):
        raw("batch", "DARK", 30, i, noise=i - 1)
        raw("batch", "FLAT_DARK", 2, i, noise=i - 1)
    # A single matched flat plus two distinctly timed, model-corrected ones.
    for index, t in enumerate((2, 3, 5)):
        raw("batch", "FLAT", t, index, dose=8000 + 2000 * index)
    bad = raw("batch", "FLAT", 8, 0, dose=8000)
    before = {p: digest(p) for p in tmp_path.rglob("*.fits")}
    cfg = tmp_path / "observatory.yaml"
    cfg.write_text(yaml.safe_dump(options), encoding="utf-8")
    job = create_job(source, cfg)
    choices = job["calibration"]["exposures"][str(light)]
    assert choices["status"] == "READY"
    master = load_master(config, choices["flat"])
    assert {r["strategy"] for r in master.manifest["definition"]["flat_offsets"].values()} == {
        "matched",
        "linear_dark",
    }
    assert len(flat_dependencies(master, config)[0]) == 1
    assert job["calibration"]["frames"][str(bad)]["status"] == "REJECTED"
    with master.images() as images:
        np.testing.assert_allclose(images["DATA"].rows(0, 3), illumination[:3], atol=1e-12)
        assert np.all(images["VAR"].rows(0, 3) > 0)
    with connect(config.work_dir) as db:
        db.execute("UPDATE task SET state='VALIDATING' WHERE job=?", (job["id"],))
    outcome = run_job(config.work_dir, job["id"], retry=True)
    assert outcome["counts"].get("PARTIAL", 0) == 1
    (fits_path,) = config.work_dir.rglob("science.fits")
    validate_product(fits_path)
    with fits.open(fits_path, checksum=True) as hdus:
        assert hdus[0].header["FLATCAL"] == "linear_dark,matched"
        assert hdus["SCI"].shape == illumination.shape
        np.testing.assert_allclose(hdus["SCI"].section[0:3], 5000, atol=1e-9)
        assert np.isfinite(hdus["ERR"].section[0:3]).all()
    assert {p: digest(p) for p in before} == before


@pytest.mark.parametrize(
    ("slope", "quadratic", "mode", "bias"),
    [
        (0, 0, "single", True),
        (2, 5, "single", False),
        (2, 0, "hdr", False),
        (0, 0, "unknown", False),
    ],
)
def test_alternative_science_gates(tmp_path, slope, quadratic, mode, bias):
    raw, path, config, _, _, _, _ = _fixture(
        tmp_path, slope=slope, quadratic=quadratic, mode=mode, bias=bias
    )
    profile = load_profile(path)
    target = inspect_frame(raw("use", "FLAT", 3, 0, dose=8000), config)
    detector, optics = detector_key(target, config), optical_key(target, config)
    assert profile.eligible("short_dark", target, detector, optics) == bias
    assert profile.eligible("bias", target, detector, optics) == bias
    assert profile.eligible("linear_dark", target, detector, optics) == bias
    for setting in ({"GAIN": 22}, {"CCD-TEMP": -9}, {"OPTICID": "other-train"}):
        frame = inspect_frame(raw("other", "FLAT", 3, 0, dose=8000, **setting), config)
        assert not profile.eligible(
            "short_dark", frame, detector_key(frame, config), optical_key(frame, config)
        )
        frame.path.unlink()
    out = inspect_frame(raw("use", "FLAT", 30, 0, dose=8000), config)
    assert not profile.eligible("linear_dark", out, detector_key(out, config), optics)


def test_profile_schema_and_unvalidated_fallback(tmp_path):
    raw, path, config, _, _, _, _ = _fixture(tmp_path)
    payload = json.loads((path / "profile.json").read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="inconsistent"):
        DetectorProfile.model_validate({**payload, "validation_inputs": payload["fit_inputs"]})
    with pytest.raises(ValueError, match="inconsistent"):
        DetectorProfile.model_validate(
            {**payload, "detector": {**payload["detector"], "camera": payload["detector"]["model"]}}
        )
    payload["validation"]["linear_dark"]["max_dark_residual_adu"] += 1
    with pytest.raises(ValueError, match="recorded withheld measurements"):
        DetectorProfile.model_validate(payload)
    with (path / "planes.fits").open("ab") as stream:
        stream.write(b"invalid")
    with pytest.raises(ProfileError, match="checksum mismatch"):
        load_profile(path)
    light = raw("batch", "LIGHT", 30, 0, dose=5000)
    for i in range(3):
        raw("batch", "DARK", 30, i, noise=i - 1)
        raw("batch", "FLAT", 3, i, dose=8000 + 1000 * i)
    raw("batch", "FLAT", 5, 0, dose=8000, CAMERAID="")
    _, lights, calibrations, entries = inventory(tmp_path / "batch", config)
    planner = CalibrationPlanner(config, entries, False)
    planner.screen(calibrations)
    report = planner.plan(lights, None, None)
    assert "checksum mismatch" in report["detector_profile_errors"][str(path)]
    assert "independently validated" in report["exposures"][str(light)]["reason"]


def test_parameter_uncertainty_against_independent_monte_carlo():
    from ohobs_pipeline.dark_characterization import _fit_planes

    times = np.array([0.1, 0.4, 2.0, 4.0])
    estimate_t = 1.0
    group_var = np.array([0.1, 0.4, 1.2, 2.0])
    expected = 720 + 3.5 * times
    params = _fit_planes(
        expected[:, None, None], group_var[:, None, None], times, 0, [3] * 4, False
    )
    delta = estimate_t - times.mean()
    variance = float(
        (params["VOFF"] + delta**2 * params["VSLOPE"] + 2 * delta * params["COV"])[0, 0]
    )
    rng = np.random.default_rng(234451)
    samples = rng.normal(expected[:, None], np.sqrt(group_var[:, None]), size=(4, 50000))
    # Direct uncentered regressions on random realizations avoid reusing OSP's covariance formula.
    fit, *_ = np.linalg.lstsq(np.column_stack([np.ones_like(times), times]), samples, rcond=None)
    predictions = fit[0] + estimate_t * fit[1]
    assert predictions.mean() == pytest.approx(723.5, abs=0.01)
    assert predictions.var(ddof=1) == pytest.approx(variance, rel=0.02)
    assert np.mean(abs(predictions - 723.5) <= np.sqrt(variance)) == pytest.approx(0.6827, abs=0.01)


def test_atomic_publication_recovers_from_transient_windows_sharing_error(tmp_path, monkeypatch):
    from ohobs_pipeline import integrity

    target = tmp_path / "master"
    path_type = type(target)
    rename = path_type.rename
    attempts = []

    def transient(path, destination):
        attempts.append(path)
        if len(attempts) == 1:
            exc = PermissionError("staged file briefly held by another process")
            exc.winerror = 5
            raise exc
        return rename(path, destination)

    monkeypatch.setattr(integrity, "_WINDOWS", True)
    monkeypatch.setattr(path_type, "rename", transient)
    with integrity.publish_directory(target) as stage:
        (stage / "manifest.json").write_text("{}", encoding="utf-8")
    assert len(attempts) == 2
    assert (target / "manifest.json").read_text(encoding="utf-8") == "{}"
    assert not attempts[0].exists()
