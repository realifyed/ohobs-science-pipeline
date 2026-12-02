from types import SimpleNamespace

import numpy as np
import pytest
from astropy.io import fits

from ohobs_pipeline.config import Config
from ohobs_pipeline.dq import DQ, raw_mask
from ohobs_pipeline.ingest import _time


@pytest.mark.parametrize("temperature", [None, "nan", "inf"])
def test_incomplete_or_nonfinite_characterization_is_rejected(temperature):
    settings = {
        "camera": "T1",
        "readout": "Full",
        "gain": 30,
        "offset": 30,
        "bin_x": 1,
        "bin_y": 1,
        "unit": "adu",
        "temperature_max_c": -10,
    }
    if temperature is not None:
        settings["temperature_min_c"] = temperature
    with pytest.raises(ValueError, match="evidence|temperature range"):
        Config.model_validate(
            {
                "node": "audit",
                "detector": {
                    "evidence": "test",
                    "characterized_settings": settings,
                },
            }
        )


def test_exposure_timestamps_preserve_submillisecond_precision():
    header = fits.Header({"DATE-OBS": "2026-12-02T01:02:03.1234567", "TIMESYS": "UTC"})
    start, midpoint, end, scale, _ = _time(header, 0.14538)
    assert (start, midpoint, end, scale) == (
        "2026-12-02T01:02:03.1234567",
        "2026-12-02T01:02:03.1961467",
        "2026-12-02T01:02:03.2688367",
        "utc",
    )


def test_infinity_is_missing_data_rather_than_measured_saturation():
    values = {
        "camera": "test",
        "readout": "Full",
        "gain": 1,
        "offset": 1,
        "bin_x": 1,
        "bin_y": 1,
        "unit": "adu",
    }
    cfg = Config.model_validate(
        {
            "node": "audit",
            "detector": {
                "evidence": "synthetic",
                "saturation": 100,
                "linear_max": 90,
                "characterized_settings": {
                    **values,
                    "temperature_min_c": 0,
                    "temperature_max_c": 0,
                },
            },
        }
    )
    mask = raw_mask(np.array([[np.inf, 100.0]]), SimpleNamespace(values={**values, "temp": 0}), cfg)
    assert mask.tolist() == [[int(DQ.NONFINITE), int(DQ.SATURATED | DQ.NONLINEAR_RESPONSE)]]
