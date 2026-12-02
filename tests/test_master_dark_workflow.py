import shutil
from pathlib import Path

import numpy as np
import pytest
import yaml
from astropy.io import fits
from conftest import frame_file

from ohobs_pipeline.integrity import digest
from ohobs_pipeline.jobs import create_job, run_job
from ohobs_pipeline.masters import CalibrationError, list_masters, load_master
from ohobs_pipeline.pipeline import reduce_exposure


def dark_stack(directory, dataset, exposure, *, count=5, start=0, temperature=-10):
    return [
        frame_file(
            directory / f"dark-{exposure}-{temperature}-{index}.fits",
            np.full(dataset["raw"].shape, 1010.0 + index),
            "DARK",
            exposure,
            temp=temperature,
        )
        for index in range(start, start + count)
    ]


def test_mixed_batch_builds_and_reuses_one_master_per_matching_stack(dataset, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(Path.cwd() / "src"))
    config = dataset["config"]
    first_light = dataset["light"]
    source = first_light.parent
    second_light = frame_file(source / "short light.fits", dataset["raw"], "LIGHT", 60)
    repeat_light = source / "second long light.fits"
    shutil.copyfile(first_light, repeat_light)
    cal = source / "calibration"
    long_darks = dark_stack(cal, dataset, 120)
    short_darks = dark_stack(cal, dataset, 60)
    dark_stack(cal, dataset, 120, temperature=-5)
    shutil.copyfile(long_darks[0], cal / "duplicate.fit")
    for name in ("flat_dark", "flat"):
        raw = Path(dataset[name].manifest["frames"][0]["path"])
        shutil.copyfile(raw, cal / raw.name)

    preview = create_job(source, dataset["config_path"], dry_run=True)
    assert preview["count"] == 3
    assert len(list(list_masters(config))) == 3
    assert not (config.work_dir / "jobs.sqlite3").exists()

    result = create_job(source, dataset["config_path"])
    assert result["counts"] == {"PARTIAL": 3}
    raw_for_light = {
        str(first_light): long_darks,
        str(repeat_light): long_darks,
        str(second_light): short_darks,
    }
    for row in result["frames"]:
        identifier = preview["dark_by_path"][row["path"]]
        assert identifier != dataset["dark"].id
        assert fits.getval(row["outcome"]["path"], "DARKID") == identifier
        master = load_master(config, identifier)
        assert master.manifest["definition"]["inputs"] == sorted(
            digest(path) for path in raw_for_light[row["path"]]
        )
    assert len(list(list_masters(config))) == 5
    assert create_job(source, dataset["config_path"]) == result
    for raw in cal.glob("*"):
        raw.unlink()
    assert run_job(config.work_dir, result["id"]) == result
    reuse = reduce_exposure(second_light, config, mode="calibrate", dry_run=True)
    assert reuse["masters"]["dark"]["id"] == preview["dark_by_path"][str(second_light)]


def test_configured_master_wins_and_can_be_reused_without_raw_darks(dataset, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(Path.cwd() / "src"))
    config_path = dataset["config_path"]
    options = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    options["master_dark_id"] = dataset["dark"].id
    config_path.write_text(yaml.safe_dump(options), encoding="utf-8")
    for raw in dataset["dark"].manifest["frames"]:
        Path(raw["path"]).unlink()

    light = dataset["light"]
    new_darks = dark_stack(light.parent, dataset, 120)
    result = create_job(light.parent, config_path)
    assert result["counts"] == {"PARTIAL": 1}
    assert fits.getval(result["frames"][0]["outcome"]["path"], "DARKID") == dataset["dark"].id
    for raw in new_darks:
        raw.unlink()
    repeated = create_job(light.parent, config_path)
    assert repeated["id"] != result["id"]  # The input audit has changed.
    assert repeated["frames"][0]["outcome"]["reused"]
    assert repeated["frames"][0]["outcome"]["path"] == result["frames"][0]["outcome"]["path"]
    assert len(list(list_masters(dataset["config"]))) == 3


def test_single_reduction_uses_calibration_directory_and_checks_explicit_id(dataset, tmp_path):
    calibration = tmp_path / "incoming"
    config = dataset["config"].model_copy(update={"calibration_dir": calibration})
    light = dataset["light"]
    dark_stack(calibration, dataset, 90)
    dark_stack(calibration, dataset, 120, count=4)
    fallback = reduce_exposure(light, config, mode="calibrate", dry_run=True)
    assert fallback["masters"]["dark"]["id"] == dataset["dark"].id

    dark_stack(calibration, dataset, 120, count=1, start=4)
    preview = reduce_exposure(light, config, mode="calibrate", dry_run=True)
    new_id = preview["dark_build"]["id"]
    assert not (config.work_dir / "masters" / new_id).exists()
    result = reduce_exposure(light, config, mode="calibrate")
    assert fits.getval(result["path"], "DARKID") == new_id
    assert reduce_exposure(light, config, mode="calibrate")["reused"]

    pinned = config.model_copy(update={"master_dark_id": dataset["dark"].id})
    assert (
        reduce_exposure(light, pinned, dry_run=True)["masters"]["dark"]["id"] == dataset["dark"].id
    )
    override = reduce_exposure(light, pinned, dark_id=new_id, dry_run=True)
    assert override["masters"]["dark"]["id"] == new_id
    with pytest.raises(CalibrationError, match="expected one compatible DARK"):
        reduce_exposure(light, pinned, dark_id=dataset["flat_dark"].id, dry_run=True)
