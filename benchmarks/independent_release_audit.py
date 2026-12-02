"""Known-truth marginal variance, covariance and artifact checks."""

import json
from time import perf_counter
from types import SimpleNamespace

import numpy as np

from ohobs_pipeline.config import Config
from ohobs_pipeline.dq import DQ, flag_cosmic_candidates, raw_mask
from ohobs_pipeline.flat_normalization import mean_model
from ohobs_pipeline.reduction import propagate


def deterministic_flags():
    values = {
        "camera": "test",
        "readout": "Full",
        "gain": 0,
        "offset": 1,
        "bin_x": 1,
        "bin_y": 1,
        "unit": "adu",
    }
    config = Config.model_validate(
        {
            "node": "audit",
            "detector": {
                "evidence": "fixture",
                "saturation": 100,
                "linear_max": 80,
                "characterized_settings": {
                    **values,
                    "temperature_min_c": -5,
                    "temperature_max_c": -5,
                },
                "bad_pixels_yx": [[i, 0] for i in range(3)],
                "hot_pixels_yx": [[0, 1]],
                "dead_pixels_yx": [[1, 1]],
            },
        }
    )
    image = np.array([[0, 20, 100, 90], [0, 20, np.nan, np.inf], [0, -3, 5, 5]])
    dq = raw_mask(image, SimpleNamespace(values={**values, "temp": -5}), config)
    assert np.all(dq[:, 0] == DQ.BAD_PIXEL)
    assert dq[0, 1] == DQ.HOT_PIXEL and dq[1, 1] == DQ.DEAD_PIXEL
    assert dq[0, 2] == DQ.SATURATED | DQ.NONLINEAR_RESPONSE
    assert dq[0, 3] == DQ.NONLINEAR_RESPONSE
    assert dq[1, 2] == DQ.NONFINITE
    assert dq[1, 3] == DQ.NONFINITE
    response = np.ones_like(image)
    response[2, 2:] = (0, np.nan)
    result = propagate(
        image, np.zeros_like(image), response, response, response, np.ones_like(image), 1, dq, 0.1
    )
    assert np.all(result.dq[2, 2:] == DQ.FLAT_INVALID)
    assert np.all(np.isnan(result.science[2, 2:])) and result.science[2, 1] == -3
    return int(np.count_nonzero(result.dq))


def run():
    start = perf_counter()
    n = 200_000
    rng = np.random.default_rng(9872)
    gain = 2.0
    signal = 180.0
    flat = 0.8
    v_dark, v_temporal, v_flat = 2.0, 9.0, 2e-7
    physical_raw = rng.normal(400 + signal, np.sqrt(signal / gain + v_temporal), n)
    dark = rng.normal(400, np.sqrt(v_dark), n)
    response = rng.normal(flat, np.sqrt(v_flat), n)
    flags = np.zeros(n, np.uint16)
    result = propagate(
        physical_raw,
        dark,
        response,
        np.full(n, v_dark),
        np.full(n, v_flat),
        np.full(n, v_temporal),
        gain,
        flags,
        0.1,
        expected_signal=np.full(n, signal),
    )
    reference = (physical_raw - dark) / response
    variance_ref = (signal / gain + v_temporal + v_dark) / flat**2 + signal**2 * v_flat / flat**4
    ratio = float(np.var(reference, ddof=1) / variance_ref)
    coverage = float(np.mean(abs(reference - signal / flat) < np.sqrt(variance_ref)))
    np.testing.assert_allclose(result.science, reference, rtol=2e-12, atol=2e-12)
    expected_variance = (signal / gain + v_temporal + v_dark) / response**2
    expected_variance += signal**2 * v_flat / response**4
    np.testing.assert_allclose(result.variance, expected_variance, rtol=2e-12, atol=2e-12)
    assert abs(ratio - 1) < 0.02 and abs(coverage - 0.6827) < 0.01

    signal_map = np.array([[1000.0, 1200.0]])
    var_map = np.array([[0.25, 0.36]])
    sample = rng.normal(signal_map[0], np.sqrt(var_map[0]), (n, 2))
    standardized = sample / np.mean(sample, axis=1)[:, None]
    m = signal_map.mean()
    jacobian = np.eye(2) / m - signal_map.T / (2 * m**2)
    analytical = jacobian @ np.diag(var_map[0]) @ jacobian.T
    propagated = var_map.copy()
    mean_model(signal_map.copy(), propagated, np.ones((1, 2), bool), np.empty((1, 2)))
    np.testing.assert_allclose(propagated[0], analytical.diagonal(), rtol=2e-12)
    mc_cov = np.cov(standardized.T)
    covariance_ratio = float(mc_cov[0, 1] / analytical[0, 1])
    assert abs(covariance_ratio - 1) < 0.02

    y, x = np.indices((96, 96))
    field = 100 + 120 * np.exp(-((x - 30.3) ** 2 + (y - 31.5) ** 2) / 4)
    field += 40 * np.exp(-((x - 60) ** 2 / 80 + (y - 65) ** 2 / 48))
    field[48, 15:46] += 60
    field[16, 16] += 250  # isolated cosmic ray
    field[16, 62] += 250  # identically sampled unresolved transient
    mask = np.zeros(field.shape, np.uint16)
    before = field.copy()
    flag_cosmic_candidates(field, np.full(field.shape, 4.0), mask, 6)
    assert np.array_equal(field, before)
    assert mask[16, 16] == DQ.COSMIC_RAY_CANDIDATE
    return {
        "trial_count": n,
        "marginal_variance_ratio": ratio,
        "one_sigma_coverage": coverage,
        "normalization_covariance_ratio": covariance_ratio,
        "cosmic_candidate_pixels": np.argwhere(mask).tolist(),
        "injected_labels": {
            "cosmic": [16, 16],
            "unresolved_transient": [16, 62],
            "resolved_star_peak": [31, 30],
            "streak_row": 48,
        },
        "deterministic_flagged_pixels": deterministic_flags(),
        "elapsed_s": perf_counter() - start,
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
