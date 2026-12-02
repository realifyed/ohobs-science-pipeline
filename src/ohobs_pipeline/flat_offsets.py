"""Resolve and record per-exposure additive corrections for normalized flats."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from .config import Config
from .detector_profile import Profile, Strategy, prediction, residual_plane
from .dq import DQ
from .ingest import Frame
from .practical_dark import PracticalDark, practical_planes

if TYPE_CHECKING:
    from .masters import Master


@dataclass(frozen=True)
class ProfilePlane:
    images: dict
    key: str
    strategy: Strategy
    delta: float

    def rows(self, start: int, stop: int):
        if self.key == "TEMPVAR":
            return self.images[self.key].rows(start, stop)
        signal, variance = prediction(self.images, self.strategy, self.delta, start, stop)
        if self.key == "DATA":
            return signal
        if self.key == "DQ":
            return np.where(
                np.isfinite(signal) & np.isfinite(variance), 0, int(DQ.CALIBRATION_SUSPECT)
            )
        residual = self.images[residual_plane(self.strategy)].rows(start, stop)
        # Treat the discrepancy envelope as an error allowance. This does not
        # assign a Gaussian distribution to the measured systematic residual.
        return (np.sqrt(variance) + residual) ** 2


@dataclass(frozen=True)
class FlatOffset:
    strategy: Strategy
    exposure: float
    master: "Master | None" = None
    profile: Profile | None = None
    practical: PracticalDark | None = None
    practical_images: tuple[dict, ...] = ()
    screened_scale: float | None = None

    @property
    def samples(self) -> set[str]:
        if self.profile is not None:
            return self.profile.samples
        if self.practical is not None:
            return self.practical.samples
        assert self.master is not None
        return set(self.master.manifest["definition"]["inputs"])

    def definition(self) -> dict:
        record = {"strategy": self.strategy, "exposure_s": self.exposure}
        if self.practical is not None:
            return self.practical.record(self.exposure)
        if self.profile is not None:
            evidence = self.profile.evidence
            check = evidence.validation[self.strategy]
            return {
                **record,
                "profile_id": self.profile.id,
                "planes_sha256": evidence.planes_sha256,
                "temperature_c": evidence.temperature_c,
                "validation": check.model_dump(mode="json", exclude={"measurements"}),
                "budget": evidence.budget.model_dump(mode="json"),
                "justification": "independent capped and normalized-flat comparison",
            }
        assert self.master is not None
        return {
            **record,
            "master_id": self.master.id,
            "sha256": self.master.manifest["sha256"],
            "justification": "exposure-matched capped reference includes electronic offset",
        }

    @contextmanager
    def images(self) -> Iterator[dict]:
        if self.practical is not None:
            if self.practical_images:
                yield practical_planes(self.practical, self.practical_images, self.exposure)
            else:
                with self.practical.images() as images:
                    yield practical_planes(self.practical, images, self.exposure)
        elif self.profile is None:
            assert self.master is not None
            with self.master.images() as images:
                yield images
        else:
            with self.profile.images() as images:
                delta = self.exposure - self.profile.evidence.fit_pivot_s
                yield {
                    k: ProfilePlane(images, k, self.strategy, delta)
                    for k in ("DATA", "VAR", "TEMPVAR", "DQ")
                }


def detector_aware(config: Config) -> bool:
    return bool(config.calibration.flat_strategy or config.calibration.detector_profiles)


def validate_flat_signal(offset: FlatOffset, measurements: dict) -> list[str]:
    if offset.profile is None:
        return []
    budget = offset.profile.evidence.budget
    normalization = measurements["offset_corrected_median"]
    peak = measurements["offset_corrected_peak_absolute"]
    bound = offset.profile.evidence.validation[offset.strategy].max_dark_residual_adu
    if measurements["linearity_limit"] is None or measurements["saturation_limit"] is None:
        return ["detector-aware fallback requires measured flat saturation and linearity limits"]
    if normalization is None or peak is None or normalization < budget.min_flat_signal_adu:
        return ["flat falls below the profile's validated signal regime"]
    if normalization <= bound or (
        bound * (1 + peak / normalization) / (normalization - bound) > budget.max_flat_fraction
    ):
        return ["validated additive residual exceeds this flat's normalization error budget"]
    return []


def eligible_offsets(frame: Frame, detector: dict, optics: dict, profiles, excluded: set[str]):
    for profile in profiles:
        if profile.samples & excluded:
            continue
        for strategy in ("short_dark", "linear_dark", "bias"):
            if profile.eligible(strategy, frame, detector, optics):
                yield FlatOffset(strategy, frame.values["exposure"], profile=profile)
