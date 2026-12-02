"""Versioned evidence and tile access for detector additive calibration."""

import re
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import Field, model_validator

from .config import Settings
from .ingest import REQUIRED_SETTINGS, Frame, Image, file_signature, open_fits
from .integrity import digest, identity, read_json

Strategy = Literal["matched", "short_dark", "linear_dark", "bias"]
ALTERNATIVES: tuple[Strategy, ...] = ("short_dark", "linear_dark", "bias")
HASH = r"^[0-9a-f]{64}$"


class Budget(Settings):
    max_residual_adu: float = Field(gt=0)
    max_flat_fraction: float = Field(gt=0, lt=1)
    max_exposure_gap_s: float = Field(gt=0)
    min_flat_signal_adu: float = Field(gt=0)


class Validation(Settings):
    exposures_s: tuple[float, ...]
    max_dark_residual_adu: float = Field(ge=0)
    max_flat_fraction: float = Field(ge=0)
    measurements: tuple[dict, ...]

    @model_validator(mode="after")
    def measured_limits(self):
        try:
            consistent = (
                tuple(m["exposure_s"] for m in self.measurements) == self.exposures_s
                and max(m["dark_residual_adu"]["max_absolute"] for m in self.measurements)
                == self.max_dark_residual_adu
                and max(m["normalized_flat_max_absolute"] for m in self.measurements)
                == self.max_flat_fraction
            )
        except (ValueError, KeyError, TypeError):
            consistent = False
        if not consistent:
            raise ValueError("profile limits must match the recorded withheld measurements")
        return self

    def passes(self, budget: Budget) -> bool:
        exposures = self.exposures_s
        return (
            len(exposures) >= 3
            and exposures[0] > 0
            and all(0 < b - a <= budget.max_exposure_gap_s for a, b in pairwise(exposures))
            and self.max_dark_residual_adu <= budget.max_residual_adu
            and self.max_flat_fraction <= budget.max_flat_fraction
        )


class DetectorProfile(Settings):
    schema_version: Literal[1]
    created_utc: str
    software: dict[str, str]
    instrument: dict[str, str | None]
    detector: dict
    optics: dict
    temperature_c: float
    mode: Literal["single", "hdr", "unknown"]
    mode_evidence: str = Field(min_length=1)
    origin: str | tuple[str, str]
    budget: Budget
    fit_inputs: tuple[str, ...]
    validation_inputs: tuple[str, ...]
    fit_exposures_s: tuple[float, ...]
    reference_exposure_s: float
    fit_pivot_s: float
    measurements: dict
    validation: dict[Strategy, Validation]
    planes_sha256: str = Field(pattern=HASH)

    @model_validator(mode="after")
    def consistent_evidence(self):
        fit = self.fit_exposures_s
        samples = self.fit_inputs + self.validation_inputs
        if (
            len(fit) < 3
            or tuple(sorted(set(fit))) != fit
            or fit[0] < 0
            or not fit[0] <= self.fit_pivot_s <= fit[-1]
            or self.reference_exposure_s not in fit
            or self.reference_exposure_s <= 0
            or len(self.fit_inputs) < 3 * len(fit)
            or len(self.validation_inputs) < 12
            or len(set(samples)) != len(samples)
            or any(not re.fullmatch(HASH, s) for s in samples)
            or any(self.detector.get(k) is None for k in REQUIRED_SETTINGS)
            or self.detector.get("unit") != "adu"
            or self.detector.get("camera") == self.detector.get("model")
            or not self.mode_evidence.strip()
            or "matched" in self.validation
            or ("bias" in self.validation and fit[0] != 0)
        ):
            raise ValueError("inconsistent detector profile evidence")
        for validation in self.validation.values():
            if any(not fit[0] <= t <= fit[-1] for t in validation.exposures_s):
                raise ValueError("withheld exposures exceed the fitted interval")
        return self


class ProfileError(ValueError):
    """A profile could not justify an additive correction."""


@dataclass(frozen=True)
class Profile:
    directory: Path
    evidence: DetectorProfile
    signature: tuple[int, int, int, int, int]

    @property
    def id(self) -> str:
        return identity(self.evidence.model_dump(mode="json"))

    @property
    def samples(self) -> set[str]:
        return set(self.evidence.fit_inputs + self.evidence.validation_inputs)

    def eligible(self, strategy: Strategy, frame: Frame, detector: dict, optics: dict) -> bool:
        evidence = self.evidence
        check = evidence.validation.get(strategy)
        return bool(
            check
            and check.passes(evidence.budget)
            and evidence.mode == "single"
            and "hdr" not in str(detector.get("readout", "")).casefold()
            and instance_identity(frame)
            and evidence.detector == detector
            and evidence.optics == optics
            and evidence.origin == frame.origin
            and evidence.temperature_c == frame.values["temp"]
            and check.exposures_s[0] <= frame.values["exposure"] <= check.exposures_s[-1]
        )

    @contextmanager
    def images(self):
        path = self.directory / "planes.fits"
        if self.signature != file_signature(path):
            raise ProfileError("detector profile planes changed after verification")
        with open_fits(path) as hdus:
            yield {h.name: Image(h) for h in hdus[1:]}
        if self.signature != file_signature(path):
            raise ProfileError("detector profile planes changed while reading")


def instance_identity(frame: Frame) -> bool:
    """Require a device identity rather than an instrument model fallback."""
    return (
        frame.sources["camera"]["selected"] in ("CAMERAID", "operator")
        and frame.values["camera"] != frame.values["model"]
    )


def load_profile(path: Path) -> Profile:
    evidence = DetectorProfile.model_validate(read_json(path / "profile.json"))
    signature = file_signature(path / "planes.fits")
    if digest(path / "planes.fits") != evidence.planes_sha256:
        raise ProfileError("detector profile plane checksum mismatch")
    shape = tuple(evidence.detector["shape"])
    with open_fits(path / "planes.fits") as hdus:
        required = {"OFFSET", "SLOPE", "VOFF", "VSLOPE", "COV", "SHORT", "VSHORT", "TEMPVAR"}
        required.update(residual_plane(s) for s in evidence.validation)
        if "bias" in evidence.validation:
            required.update(("BIAS", "VBIAS"))
        if not required.issubset({h.name for h in hdus[1:]}) or any(
            h.shape != shape or h.header["BITPIX"] != -64 for h in hdus[1:]
        ):
            raise ProfileError("detector profile planes or dimensions are invalid")
    if signature != file_signature(path / "planes.fits"):
        raise ProfileError("detector profile planes changed while verifying")
    return Profile(path, evidence, signature)


def residual_plane(strategy: Strategy) -> str:
    return {"short_dark": "RSHORT", "linear_dark": "RLINEAR", "bias": "RBIAS"}[strategy]


def prediction(images, strategy: Strategy, delta: float, start: int, stop: int):
    """Return additive signal and fitted parameter variance at this exposure."""
    if strategy == "linear_dark":
        offset, slope, voff, vslope, cov = (
            images[key].rows(start, stop) for key in ("OFFSET", "SLOPE", "VOFF", "VSLOPE", "COV")
        )
        return offset + delta * slope, np.maximum(voff + 2 * delta * cov + delta**2 * vslope, 0)
    signal, variance = ("SHORT", "VSHORT") if strategy == "short_dark" else ("BIAS", "VBIAS")
    return images[signal].rows(start, stop), images[variance].rows(start, stop)
