"""Unvalidated per-pixel dark extrapolation authorized by practical mode."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

import numpy as np

from .config import Config
from .integrity import identity

if TYPE_CHECKING:
    from .masters import Master

UNVALIDATED = "UNVALIDATED"
STRATEGY = "practical_linear"
WARNINGS = (
    "Short-exposure extrapolation is unvalidated. Electronic offset may vary with exposure.",
    "The effective slope may include electronics as well as physical dark current.",
    "Correlated calibration errors, HDR response, and extrapolation systematics are unmeasured.",
    "Science ERR is withheld for approximate flat calibration.",
)


@dataclass(frozen=True)
class PracticalDark:
    masters: tuple["Master", ...]

    @cached_property
    def times(self) -> np.ndarray:
        return np.array([m.manifest["definition"]["exposure"] for m in self.masters])

    @cached_property
    def basis(self) -> list[dict]:
        return [
            {
                "id": m.id,
                "sha256": m.manifest["sha256"],
                "exposure_s": m.manifest["definition"]["exposure"],
            }
            for m in self.masters
        ]

    @cached_property
    def id(self) -> str:
        return identity({"strategy": STRATEGY, "basis": self.basis})

    @cached_property
    def samples(self) -> set[str]:
        return {h for m in self.masters for h in m.manifest["definition"]["inputs"]}

    def compatible(self, exposure, temperature, detector, origin, config: Config) -> bool:
        from .masters import master_origin

        return (
            config.calibration.flat_strategy == "practical"
            and len(self.times) >= 3
            and bool(np.all(np.diff(self.times) > 0))
            and float(self.times[0]) > 0
            and 0 < exposure <= float(self.times[-1])
            and sum(len(m.manifest["definition"]["inputs"]) for m in self.masters)
            == len(self.samples)
            and all(
                m.manifest["definition"]["kind"] == "DARK"
                and len(m.manifest["definition"]["inputs"]) >= config.calibration.min_frames
                and m.manifest["definition"]["detector"] == detector
                and master_origin(m) == origin
                and all(
                    abs(t - temperature) <= config.calibration.temperature_tolerance_c + 1e-12
                    for t in m.manifest["definition"]["temperature_range"]
                )
                for m in self.masters
            )
        )

    def weights(self, exposure: float):
        delta = self.times - self.times.mean()
        return 1 / len(self.times) + (exposure - self.times.mean()) * delta / np.dot(delta, delta)

    def record(self, exposure: float) -> dict:
        return {
            "strategy": STRATEGY,
            "exposure_s": exposure,
            "model_id": self.id,
            "basis": self.basis,
            "weights": self.weights(exposure).tolist(),
            "fit_range_s": self.times[[0, -1]].tolist(),
            "extrapolated": bool(exposure < self.times[0]),
            "calibration_validation": UNVALIDATED,
            "justification": "operator enabled practical mode; linear fit to compatible capped darks",
        }

    @contextmanager
    def images(self):
        with ExitStack() as stack:
            yield tuple(stack.enter_context(m.images()) for m in self.masters)

    def diagnostics(self, images, shape) -> dict:
        """Summarize every 16th pixel on both axes, with no independent validation claim."""
        stride = 16
        tiles = []
        for start in range(0, shape[0], 128):
            end = min(start + 128, shape[0])
            tiles.append([im["DATA"].rows(start, end)[::stride, ::stride].copy() for im in images])
        values = np.concatenate(tiles, axis=1)
        offset = np.einsum("i,ijk->jk", self.weights(0), values)
        slope = np.einsum("i,ijk->jk", self.weights(1) - self.weights(0), values)
        fit = offset[None] + slope[None] * self.times[:, None, None]
        residual = np.abs(values - fit)
        valid = np.isfinite(offset)
        if not np.any(valid):
            raise ValueError("practical fit has no finite sampled detector pixels")
        temporal = []
        for im in images:
            sample = np.concatenate(
                [
                    im["TEMPVAR"].rows(y, min(shape[0], y + 128))[::stride, ::stride].copy()
                    for y in range(0, shape[0], 128)
                ]
            )
            clean = sample[np.isfinite(sample)]
            temporal.append(float(np.median(clean)) if clean.size else None)
        unit = self.masters[0].manifest["definition"]["detector"]["unit"]
        return {
            "status": "ESTIMATED_FROM_OBSERVATIONAL_DARK_STACKS",
            "sample_pixels": int(valid.sum()),
            "signal_unit": unit,
            "electronic_intercept_estimate": float(np.median(offset[valid])),
            "effective_dark_slope_estimate_per_s": float(np.median(slope[valid])),
            "abs_in_fit_residual_p95_by_exposure": np.quantile(
                residual[:, valid], 0.95, axis=1
            ).tolist(),
            "temporal_dark_variance_median_by_exposure": temporal,
            "independently_measured_conversion_gain": None,
            "independently_measured_read_noise": None,
            "independently_measured_linearity_limit": None,
            "independently_measured_saturation_limit": None,
        }


@dataclass(frozen=True)
class PracticalPlane:
    images: tuple[dict, ...]
    weights: np.ndarray
    plane: str

    def rows(self, start: int, stop: int):
        if self.plane == "DQ":
            return np.bitwise_or.reduce(
                [im["DQ"].rows(start, stop).astype(np.uint16) for im in self.images]
            )
        weights = self.weights if self.plane == "DATA" else self.weights**2
        result = self.images[0][self.plane].rows(start, stop) * weights[0]
        for w, image in zip(weights[1:], self.images[1:], strict=True):
            result += w * image[self.plane].rows(start, stop)
        return result


def approximate(definition: dict) -> bool:
    return any(
        row.get("strategy") == STRATEGY for row in definition.get("flat_offsets", {}).values()
    )


def practical_basis_ids(definition: dict) -> set[str]:
    return {
        basis["id"]
        for row in definition.get("flat_offsets", {}).values()
        if row.get("strategy") == STRATEGY
        for basis in row["basis"]
    }


def practical_planes(model: PracticalDark, images: tuple[dict, ...], exposure: float) -> dict:
    return {
        name: PracticalPlane(images, model.weights(exposure), name)
        for name in ("DATA", "VAR", "DQ")
    }
