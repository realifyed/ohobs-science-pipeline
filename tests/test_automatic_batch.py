"""Exercise automated calibration, scientific products and failure isolation."""

import json
from pathlib import Path

import numpy as np
import pytest
import yaml
from astropy.io import fits
from conftest import frame_file, settings

from ohobs_pipeline.calibration_screen import screen_raw
from ohobs_pipeline.cli import main
from ohobs_pipeline.config import Config
from ohobs_pipeline.dq import DQ
from ohobs_pipeline.ingest import inspect_frame
from ohobs_pipeline.integrity import digest, read_json
from ohobs_pipeline.jobs import create_job, run_job
from ohobs_pipeline.masters import build_master, list_masters, load_master
from ohobs_pipeline.reporting import batch_report


def write_config(path, options):
    path.write_text(yaml.safe_dump(options), encoding="utf-8")
    return path


@pytest.fixture
def raw_night(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(Path.cwd() / "src"))
    root = tmp_path / "night"
    root.mkdir()
    options = settings(tmp_path)
    options["work_dir"] = str(root / "osp-work")
    options["astrometry"] = {"executable": "osp-test-solver-absent"}
    options["detector"]["flat_min_signal"] = 100
    options["quality"].update(max_fwhm_px=4.8, max_ellipticity=0.50, min_sources=5)
    cfg = write_config(root / "observatory.yaml", options)
    config = Config.model_validate(options)
    rng = np.random.default_rng(8541)
    shape = (80, 92)
    y, x = np.indices(shape)
    n = config.calibration.min_frames
    offset = 1000 + 0.2 * y
    science_darks = rng.normal(offset + 19, 2.5, size=(n, *shape))
    flat_darks = rng.normal(offset + 2, 2.1, size=(n, *shape))
    response = 0.84 + 0.32 * x / (shape[1] - 1)
    flats = rng.normal(offset + 2 + response * 22000, 10, size=(n, *shape))

    def stack(values, name, kind, exposure, filter_name="Ha"):
        return [
            frame_file(
                root / name / f"{index:02d}.fits", data, kind, exposure, filter_name=filter_name
            )
            for index, data in enumerate(values)
        ]

    dark_paths = stack(science_darks, "d", "Dark Frame", 120)
    # Some acquisition software labels matched short capped frames DARK.
    offset_paths = stack(flat_darks, "short", "DARK", 4)
    flat_paths = stack(flats, "flat-ha", "Flat Frame", 4)
    center_light = np.full(shape, 250.0)
    good = rng.normal(center_light, 1.1)
    trail = rng.normal(center_light, 1.1)
    broad = rng.normal(center_light, 1.1)
    for cy in (16, 40, 64):
        for cx in (16, 46, 75):
            dx, dy = x - cx - 0.15, y - cy + 0.2
            good += 850 * np.exp(-(dx**2 + dy**2) / (2 * 1.4**2))
            trail += 850 * np.exp(-0.5 * ((dx / 2.65) ** 2 + (dy / 1.10) ** 2))
            broad += 850 * np.exp(-(dx**2 + dy**2) / (2 * 2.25**2))
    valid = np.ones(shape, dtype=bool)
    valid[2, 2] = False
    flat_signal = flats.mean(axis=0) - flat_darks.mean(axis=0)
    scale = np.median(flat_signal[valid])
    flat = flat_signal / scale

    def light(name, signal, filter_name="Ha", exposure=120):
        return frame_file(
            root / "lights" / f"{name}.fit",
            science_darks.mean(axis=0) + flat * signal,
            "LIGHT",
            exposure,
            filter_name=filter_name,
        )

    return {
        "root": root,
        "cfg": cfg,
        "config": config,
        "options": options,
        "stack": stack,
        "flat_paths": flat_paths,
        "dark_paths": dark_paths,
        "offset_paths": offset_paths,
        "light": light,
        "good": good,
        "trail": trail,
        "broad": broad,
        "valid": valid,
        "science_darks": science_darks,
        "flat_darks": flat_darks,
        "flats": flats,
        "flat": flat,
        "scale": scale,
        "rng": rng,
    }


def test_one_command_rejects_bad_inputs_and_preserves_numerical_result(raw_night, capsys):
    night = raw_night
    light = night["light"]("good", night["good"])
    trail = night["light"]("tracking", night["trail"])
    broad = night["light"]("broad", night["broad"])
    sparse = night["light"]("sparse", night["rng"].normal(250, 1, night["good"].shape))
    missing = night["light"]("missing-flat", night["good"], "OIII")
    unknown = night["root"] / "lights" / "corrupt.fits"
    unknown.write_bytes(b"corrupt FITS")
    shape = night["good"].shape
    bad_samples = {
        "saturated": (np.full(shape, 64000.0), "saturated fraction"),
        "nonlinear": (np.full(shape, 61000.0), "nonlinear fraction"),
        "uniform": (np.full(shape, 12000.0), "uniform flat"),
        "underexposed": (night["flat_darks"].mean(axis=0) + 1, "underexposed flat"),
        "too-many-invalid": (
            np.where(np.indices(shape)[0] < 12, np.nan, night["flats"][0]),
            "insufficient usable pixels",
        ),
    }
    almost_white = np.full(shape, 59000.0)
    almost_white[0, 0] = 56000
    bad_samples["near-white"] = (almost_white, "peak-code occupancy")
    bad_paths = {
        frame_file(night["root"] / "flat-ha" / f"{name}.fits", data, "FLAT", 4): reason
        for name, (data, reason) in bad_samples.items()
    }
    missing_filter = frame_file(
        night["root"] / "flat-ha" / "missing-optics.fits", night["flats"][0], "FLAT", 4
    )
    with fits.open(missing_filter, mode="update") as hdus:
        del hdus[0].header["OPTICID"]
    bad_paths[missing_filter] = "missing calibration metadata"
    contradictory = frame_file(
        night["root"] / "flat-ha" / "conflict.fits", night["flats"][0], "FLAT", 4, OBSTYPE="DARK"
    )
    bad_paths[contradictory] = "IMAGETYP and OBSTYPE disagree"
    bad_dark = frame_file(
        night["root"] / "d" / "rejected.fits", np.full(shape, 64000.0), "DARK", 120
    )
    bad_paths[bad_dark] = "saturated fraction"
    duplicate = night["root"] / "flat-ha" / "duplicate.fits"
    duplicate.write_bytes(night["flat_paths"][0].read_bytes())
    bad_paths[duplicate] = "duplicate of"
    sources = {path: digest(path) for path in night["root"].rglob("*.fit*")}

    preview = create_job(night["root"], night["cfg"], dry_run=True)
    assert preview["count"] == 6
    assert preview["calibration"]["exposures"][str(light)]["status"] == "PLANNED"
    assert not night["config"].work_dir.exists()
    assert main(["batch", "--input", str(night["root"]), "--config", str(night["cfg"])]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["counts"] == {"FAILED": 1, "PARTIAL": 4, "QUARANTINED": 1}
    assert read_json(Path(result["report"])) == result
    assert {path: digest(path) for path in sources} == sources
    assert create_job(night["root"], night["cfg"]) == result

    entries = result["calibration"]["frames"]
    for path, reason in bad_paths.items():
        assert entries[str(path)]["status"] == "REJECTED"
        assert reason in " ".join(entries[str(path)]["reasons"])
    choices = result["calibration"]["exposures"]
    assert "compatible FLAT" in choices[str(missing)]["reason"]
    selected = choices[str(light)]
    assert all(choices[str(p)] == selected for p in (trail, broad, sparse))
    assert selected["dark"] == preview["dark_by_path"][str(light)]
    for role, paths in (
        ("dark", night["dark_paths"]),
        ("flat_dark", night["offset_paths"]),
        ("flat", night["flat_paths"]),
    ):
        master = load_master(night["config"], selected[role])
        assert master.manifest["definition"]["inputs"] == sorted(sources[p] for p in paths)
        assert result["calibration"]["master_actions"][master.id] == "BUILT"
    product = {row["path"]: row["outcome"] for row in result["frames"]}
    with fits.open(product[str(light)]["path"]) as hdus:
        usable = night["valid"]
        assert hdus[0].header["DARKID"] == selected["dark"]
        assert hdus[0].header["FLATID"] == selected["flat"]
        assert hdus[0].header["QCSTAT"] == "PASS"
        assert hdus[0].header["WCSSTAT"] == "FAILED"
        assert hdus["DQ"].data[2, 2] & int(DQ.BAD_PIXEL)
        np.testing.assert_allclose(hdus["SCI"].data[usable], night["good"][usable], atol=1e-10)
        n = len(night["dark_paths"])
        dark_var = night["science_darks"].var(axis=0, ddof=1)
        flat_var = (
            night["flats"].var(axis=0, ddof=1) + night["flat_darks"].var(axis=0, ddof=1)
        ) / (n * night["scale"] ** 2)
        expected_var = (
            night["flat"] * night["good"] / 2
            + dark_var
            + dark_var / n
            + night["good"] ** 2 * flat_var
        ) / night["flat"] ** 2
        np.testing.assert_allclose(hdus["ERR"].data[usable] ** 2, expected_var[usable], rtol=1e-10)
    for path, reason in (
        (trail, "aligned elongation suggests poor tracking"),
        (broad, "FWHM above maximum"),
        (sparse, "source count below minimum"),
    ):
        qc = product[str(path)]["quality_measurements"]
        assert qc["status"] == "FAIL"
        assert reason in qc["reasons"]
        assert Path(product[str(path)]["quality_report"]).exists()
    assert "ellipticity above maximum" in product[str(trail)]["quality_measurements"]["reasons"]
    assert batch_report(night["config"].work_dir, result["id"])["quality"] == {"PASS": 1, "FAIL": 3}


def test_reuses_qualified_masters_without_raw_and_isolates_corrupt_registry(raw_night):
    night = raw_night
    options = night["options"]
    options["calibration_screen"] = {"require_detector_limits": True}
    write_config(night["cfg"], options)
    first = night["light"]("first", night["good"])
    initial = create_job(night["root"], night["cfg"])
    assert initial["counts"] == {"PARTIAL": 1}
    chosen = initial["calibration"]["exposures"][str(first)]
    for path in (*night["dark_paths"], *night["flat_paths"], *night["offset_paths"]):
        path.unlink()
    stray = night["config"].work_dir / "masters" / "broken"
    stray.mkdir()
    (stray / "manifest.json").write_text("bad json", encoding="utf-8")
    repeated = create_job(night["root"], night["cfg"])
    assert repeated["counts"] == {"PARTIAL": 1}
    assert repeated["calibration"]["exposures"][str(first)] == chosen
    assert set(repeated["calibration"]["master_actions"].values()) == {"REUSED"}
    assert "broken" in repeated["calibration"]["master_errors"]
    assert repeated["frames"][0]["outcome"]["reused"]
    assert run_job(night["config"].work_dir, initial["id"]) == initial


def test_incomplete_flat_stack_and_shared_offsets_only_fail_affected_light(raw_night):
    night = raw_night
    ha = night["light"]("ha", night["good"])
    o = night["light"]("oxygen", night["good"], "OIII")
    so = night["light"]("short-oxygen", night["good"], "OIII", exposure=4)
    night["stack"](night["flats"], "oxygen-flat", "FLAT", 120, "OIII")
    night["stack"](night["flats"][:4], "extra-oxygen-flat", "FLAT", 10, "OIII")
    # OIII flats at 120 s cannot share the science dark inputs of the 120 s light.
    result = create_job(night["root"], night["cfg"])
    decisions = result["calibration"]["exposures"]
    assert decisions[str(ha)]["status"] == "READY"
    assert decisions[str(o)]["status"] == "FAILED"
    assert "compatible FLAT_DARK" in decisions[str(o)]["reason"]
    assert decisions[str(so)]["status"] == "READY"
    assert result["counts"] == {"FAILED": 1, "PARTIAL": 2}
    assert {m.manifest["definition"]["kind"] for m in list_masters(night["config"])} == {
        "DARK",
        "FLAT_DARK",
        "FLAT",
    }


def test_unknown_detector_limits_are_reported_and_never_guessed(raw_night):
    config = Config.model_validate({"node": "test"})
    shape = raw_night["good"].shape
    high_codes = np.linspace(60000, 65520, num=np.prod(shape)).reshape(shape)
    path = frame_file(raw_night["root"] / "unknown.fits", high_codes, "FLAT", 4)
    frame = inspect_frame(path, config)
    metrics, reasons = screen_raw(frame, config)
    assert not reasons
    assert metrics["saturated_fraction"] is metrics["nonlinear_fraction"] is None
    strict = Config.model_validate(
        {
            "node": "test",
            "calibration_screen": {"require_detector_limits": True},
        }
    )
    assert screen_raw(frame, strict)[1] == [
        "measured detector saturation and linearity limits unavailable",
    ]


def test_exposure_cannot_reuse_a_legacy_flat_with_currently_rejected_inputs(raw_night):
    night = raw_night
    for frame in night["flat_paths"]:
        frame.unlink()
    # Positive but below the characterized floor. The legacy manual path can combine it.
    readout = night["flat_darks"].mean(axis=0)
    dim = night["stack"](readout + 15 * night["flats"] / 22000, "dim", "FLAT", 4)
    master_offset = build_master(night["offset_paths"], night["config"], kind="FLAT_DARK")
    previous = build_master(dim, night["config"], flat_dark_id=master_offset.id)
    light = night["light"]("ha", night["good"])
    result = create_job(night["root"], night["cfg"])
    decision = result["calibration"]["exposures"][str(light)]
    assert result["counts"] == {"FAILED": 1}
    assert "contains a flat rejected by current screening" in decision["reason"]
    assert all(result["calibration"]["frames"][str(path)]["status"] == "REJECTED" for path in dim)
    assert previous.id not in result["calibration"]["master_actions"]


def test_temperature_windows_are_bounded_and_ambiguity_is_per_exposure(raw_night):
    night = raw_night
    night["options"]["calibration"] = {
        "temperature_tolerance_c": 0.25,
        "temperature_evidence": "test fixture with stable responses in bracketing bins",
    }
    write_config(night["cfg"], night["options"])
    for temp in (-10.2, -9.8):
        for index, data in enumerate(night["science_darks"][:3]):
            frame_file(night["root"] / "d" / f"{temp}-{index}.fits", data, "DARK", 120, temp)
    middle = night["light"]("center-bin", night["good"])
    cold = frame_file(
        night["root"] / "lights" / "cold-bin.fit",
        night["science_darks"].mean(axis=0) + night["flat"] * night["good"],
        "LIGHT",
        120,
        temp=-10.2,
    )
    result = create_job(night["root"], night["cfg"])
    choices = result["calibration"]["exposures"]
    assert "ambiguous DARK temperature stacks" in choices[str(middle)]["reason"]
    assert choices[str(cold)]["status"] == "READY"
    cold_master = load_master(night["config"], choices[str(cold)]["dark"])
    assert cold_master.manifest["definition"]["temperature_range"] == [-10.2, -10]
    assert len(cold_master.manifest["definition"]["inputs"]) == 8
    assert result["counts"] == {"FAILED": 1, "PARTIAL": 1}
    assert create_job(night["root"], night["cfg"]) == result
