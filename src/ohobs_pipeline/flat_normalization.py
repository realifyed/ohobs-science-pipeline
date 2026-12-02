"""First-order covariance contributed by a shared arithmetic flat scale."""

import numpy as np


def mean_model(data, variance, valid, conditional) -> tuple[float, dict]:
    """Normalize an independently estimated flat and retain its covariance factors.

    For F_i = X_i / M, with M the mean of N inputs, C = Var(M)/M**2 and
    D_i = Var(X_i)/M**2, Cov(F_i, F_j) for i != j is
    F_i*F_j*C - (F_i*D_j + F_j*D_i)/N.
    """
    count = int(np.count_nonzero(valid))
    scale = float(np.sum(data, where=valid, dtype=np.float64) / count)
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("flat mean must be positive and finite")
    if np.any(valid & ((variance < 0) | ~np.isfinite(variance))):
        raise ValueError("flat normalization needs valid contributing variances")
    data /= scale
    np.divide(variance, scale**2, out=conditional)
    fractional = float(np.sum(conditional, where=valid, dtype=np.float64) / count**2)
    if not np.isfinite(fractional):
        raise ValueError("flat normalization variance is nonfinite")
    for start in range(0, data.shape[0], 128):
        rows = slice(start, start + 128)
        f, d = data[rows], conditional[rows]
        remainder = np.maximum(fractional - d / count**2, 0)
        variance[rows] = ((1 - f / count) ** 2) * d + f**2 * remainder
    return scale, {
        "method": "mean_first_order",
        "pixel_count": count,
        "fractional_variance": fractional,
    }
