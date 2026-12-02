"""Independent Jacobian checks for flat scale uncertainty."""

from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits

from ohobs_pipeline.flat_normalization import mean_model
from ohobs_pipeline.integrity import read_json
from ohobs_pipeline.masters import CalibrationError, build_master
from ohobs_pipeline.pipeline import reduce_exposure


def test_mean_normalization_factors_match_independent_jacobian():
    data = np.array([[90.0, 100], [110, 120]])
    variance = np.array([[1.0, 4], [9, 16]])
    original = data.ravel().copy()
    initial_variance = variance.ravel().copy()
    base = np.empty_like(variance)
    scale, model = mean_model(data, variance, np.ones(data.shape, bool), base)
    n = len(original)
    jacobian = np.eye(n) / scale - original[:, None] / (n * scale**2)
    reference = jacobian @ np.diag(initial_variance) @ jacobian.T
    f = data.ravel()
    d = base.ravel()
    reconstructed = (
        np.diag(d)
        + np.outer(f, f) * model["fractional_variance"]
        - (np.outer(f, d) + np.outer(d, f)) / model["pixel_count"]
    )
    np.testing.assert_allclose(variance.ravel(), reference.diagonal())
    np.testing.assert_allclose(reconstructed, reference)
    np.testing.assert_allclose(reconstructed.sum(axis=0), 0, atol=1e-18)


def test_opt_in_flat_model_reaches_science_provenance(dataset):
    config = dataset["config"]
    config = config.model_copy(
        update={
            "calibration": config.calibration.model_copy(
                update={"flat_normalization": "mean_covariance"}
            )
        }
    )
    paths = [Path(frame["path"]) for frame in dataset["flat"].manifest["frames"]]
    flat = build_master(paths, config, flat_dark_id=dataset["flat_dark"].id)
    with fits.open(flat.directory / "master.fits") as hdus:
        assert hdus[0].header["FLATNORM"] == "MEAN"
        assert hdus[0].header["NORMVAR"] > 0
        assert "CONDVAR" in hdus
    with pytest.raises(CalibrationError, match="compatible FLAT"):
        reduce_exposure(dataset["light"], config, flat_id=dataset["flat"].id, dry_run=True)
    result = reduce_exposure(dataset["light"], config, flat_id=flat.id, mode="calibrate")
    science = Path(result["path"])
    provenance = read_json(science.with_name("provenance.json"))
    assert (
        provenance["definition"]["masters"]["flat"]["normalization_model"]
        == flat.manifest["normalization_model"]
    )
    with fits.open(science) as hdus:
        assert np.isfinite(hdus["ERR"].data[15, 15])
