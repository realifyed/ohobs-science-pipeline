"""Fit capped sequences and validate additive corrections on withheld data."""

from collections import defaultdict
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import numpy as np
from astropy.io import fits
from pydantic import Field

from .calibration_screen import screen_raw
from .config import Config, Settings
from .detector_profile import (
    Budget,
    DetectorProfile,
    Strategy,
    Validation,
    instance_identity,
    residual_plane,
)
from .dq import FATAL, raw_mask
from .ingest import Frame, inspect_frame, require_calibration_metadata
from .integrity import digest, publish_directory, versions, write_json
from .masters import detector_key, optical_key


class DarkSequence(Settings):
    fit_darks: tuple[Path, ...]
    withheld_darks: tuple[Path, ...]
    withheld_flats: tuple[Path, ...]
    representative_s: float = Field(gt=0)
    mode: Literal["single", "hdr", "unknown"]
    mode_evidence: str = Field(min_length=1)
    instrument: dict[str, str | None] = Field(default_factory=dict)
    budget: Budget
    hot_above_adu_per_s: float | None = Field(None, gt=0)


def _frames(paths, roles, config: Config, base: Path) -> dict[float, list[Frame]]:
    groups = defaultdict(list)
    for path in paths:
        frame = inspect_frame(base / path, config)
        require_calibration_metadata(frame, config)
        if frame.values["kind"] not in roles:
            raise ValueError(f"{path}: unexpected characterization frame type")
        limits, reasons = screen_raw(frame, config)
        if frame.values["kind"] == "FLAT" and (
            limits["linearity_limit"] is None or limits["saturation_limit"] is None
        ):
            reasons.append("withheld flats require measured saturation and linearity limits")
        if reasons:
            raise ValueError(f"{path}: " + "; ".join(reasons))
        groups[frame.values["exposure"]].append(frame)
    return dict(sorted(groups.items()))


def _stats(array):
    median = float(np.median(array))
    return {
        "median": median,
        "mad_sigma": float(1.4826 * np.median(np.abs(array - median))),
        "p99_absolute": float(np.quantile(np.abs(array), 0.99)),
        "max_absolute": float(np.max(np.abs(array))),
        "row_median_peak_to_peak": float(np.ptp(np.median(array, axis=1))),
        "column_median_peak_to_peak": float(np.ptp(np.median(array, axis=0))),
        "edge_minus_center": float(
            np.median(np.concatenate((array[0], array[-1], array[:, 0], array[:, -1])))
            - np.median(
                array[
                    array.shape[0] // 4 : 3 * array.shape[0] // 4,
                    array.shape[1] // 4 : 3 * array.shape[1] // 4,
                ]
            )
        ),
    }


def _fit_planes(means, variances, times, representative, index, include_bias):
    delta = times - times.mean()
    weight = delta / np.dot(delta, delta)
    slope = np.einsum("i,ijk->jk", weight, means)
    offset = np.mean(means, axis=0)
    planes = {
        "OFFSET": offset,
        "SLOPE": slope,
        "VOFF": np.sum(variances, axis=0) / len(times) ** 2,
        "VSLOPE": np.einsum("i,ijk->jk", weight**2, variances),
        "COV": np.einsum("i,ijk->jk", weight / len(times), variances),
        "SHORT": means[representative],
        "VSHORT": variances[representative],
        "TEMPVAR": np.mean(variances * np.asarray(index)[:, None, None], axis=0),
    }
    if include_bias:
        planes.update(BIAS=means[0], VBIAS=variances[0])
    return planes


def characterize_dark(sequence: DarkSequence, config: Config, base: Path, output: Path) -> dict:
    """Build one temperature, detector and optical configuration per profile."""
    capped = ("DARK", "FLAT_DARK", "BIAS")
    training = _frames(sequence.fit_darks, capped, config, base)
    withheld = _frames(sequence.withheld_darks, capped, config, base)
    flats = _frames(sequence.withheld_flats, ("FLAT",), config, base)
    times = np.array(list(training), dtype=np.float64)
    if (
        len(times) < 3
        or sequence.representative_s not in training
        or len(withheld) < 3
        or set(withheld) != set(flats)
        or min(withheld) < times[0]
        or max(withheld) > times[-1]
        or min(withheld) <= 0
        or any(len(group) < 3 for group in (*training.values(), *withheld.values()))
    ):
        raise ValueError(
            "need three capped repeats per level, at least three fit and withheld "
            "levels, and withheld flats at each in-range withheld level"
        )
    fit_frames = [f for group in training.values() for f in group]
    validation_frames = [f for group in (*withheld.values(), *flats.values()) for f in group]
    all_frames = fit_frames + validation_frames
    first = fit_frames[0]
    sample_flat = next(iter(flats.values()))[0]
    detector, optics = detector_key(first, config), optical_key(sample_flat, config)
    temperature = first.values["temp"]
    if not all(instance_identity(f) for f in all_frames):
        raise ValueError("detector profiles require a camera-instance ID, such as a serial number")
    if "hdr" in str(detector["readout"]).casefold() and sequence.mode == "single":
        raise ValueError("FITS readout identifies HDR; a single-gain assertion conflicts")
    if detector["unit"] != "adu" or any(
        detector_key(f, config) != detector
        or f.origin != first.origin
        or f.values["temp"] != temperature
        or (f.values["kind"] == "FLAT" and optical_key(f, config) != optics)
        for f in all_frames
    ):
        raise ValueError(
            "separate characterization by detector configuration, temperature and optics"
        )
    if len({f.sha256 for f in all_frames}) != len(all_frames):
        raise ValueError("fit and withheld inputs must have unique content hashes")
    if output.exists():
        raise ValueError("characterization output directory already exists")
    if any(output.resolve() == f.path or output.resolve() in f.path.parents for f in all_frames):
        raise ValueError("characterization output must be separate from its inputs")
    shape = first.shape
    if min(shape) < 4 or np.prod(shape) * 96 > config.memory_mib * 2**20:
        raise ValueError("detector characterization exceeds memory budget or image is too small")
    strategies: dict[Strategy, tuple[str, str]] = {
        "short_dark": ("SHORT", "VSHORT"),
        "linear_dark": ("OFFSET", "VOFF"),
    }
    if 0 in training and all(f.values["kind"] == "BIAS" for f in training[0]):
        strategies["bias"] = ("BIAS", "VBIAS")
    with publish_directory(output) as temp:
        planes, diagnostics, results = _measure(
            temp, shape, training, withheld, flats, times, strategies, sequence, config
        )
        path = temp / "planes.fits"
        fits.HDUList(
            [fits.PrimaryHDU(), *[fits.ImageHDU(data=v, name=k) for k, v in planes.items()]]
        ).writeto(path, checksum=True)
        planes.clear()
        for scratch in temp.glob("*.array"):
            scratch.unlink()
        profile = DetectorProfile(
            schema_version=1,
            created_utc=datetime.now(UTC).isoformat(),
            software=versions(),
            instrument=sequence.instrument,
            detector=detector,
            optics=optics,
            temperature_c=temperature,
            mode=sequence.mode,
            mode_evidence=sequence.mode_evidence,
            origin=first.origin,
            budget=sequence.budget,
            fit_inputs=tuple(f.sha256 for f in fit_frames),
            validation_inputs=tuple(f.sha256 for f in validation_frames),
            fit_exposures_s=tuple(float(t) for t in times),
            reference_exposure_s=sequence.representative_s,
            fit_pivot_s=float(times.mean()),
            measurements=diagnostics,
            validation=results,
            planes_sha256=digest(path),
        )
        payload = profile.model_dump(mode="json")
        write_json(temp / "profile.json", payload)
    return payload


def _measure(temp, shape, training, withheld, flats, times, strategies, sequence, config):
    def scratch(name):
        return np.memmap(temp / f"{name}.array", mode="w+", dtype="float64", shape=shape)

    planes = {}
    residuals = {s: scratch(residual_plane(s)) for s in strategies}
    work = {k: scratch(k) for k in ("MATCHED", "RAW", "DELTA")}
    reports: dict[Strategy, list[dict]] = {s: [] for s in strategies}
    representative = list(training).index(sequence.representative_s)
    sizes = [len(group) for group in training.values()]
    rows = max(
        1, min(128, config.memory_mib * 2**20 // (shape[1] * (len(times) + max(sizes)) * 96))
    )

    def mean_var(frames, images, y, stop):
        tiles = np.stack([image.rows(y, stop) for image in images])
        # Profile alternatives certify all pixels. Masked/nonfinite capped data
        # need a separately supplied, characterized detector defect policy.
        if any(
            np.any(raw_mask(t, f, config, y) & FATAL) for t, f in zip(tiles, frames, strict=True)
        ):
            raise ValueError("invalid pixel in capped characterization data")
        return tiles.mean(axis=0), tiles.var(axis=0, ddof=1) / len(frames)

    with ExitStack() as stack:
        images = [[stack.enter_context(f.image()) for f in group] for group in training.values()]
        for y in range(0, shape[0], rows):
            stop = min(y + rows, shape[0])
            results = [
                mean_var(group, im, y, stop)
                for group, im in zip(training.values(), images, strict=True)
            ]
            means, variances = (np.stack(parts) for parts in zip(*results, strict=True))
            tile = _fit_planes(means, variances, times, representative, sizes, "bias" in strategies)
            for name, array in tile.items():
                if name not in planes:
                    planes[name] = scratch(name)
                planes[name][y:stop] = array

    pivot = float(times.mean())
    for exposure, group in withheld.items():
        with ExitStack() as stack:
            images = [stack.enter_context(f.image()) for f in group]
            for y in range(0, shape[0], rows):
                stop = min(y + rows, shape[0])
                work["MATCHED"][y:stop], _ = mean_var(group, images, y, stop)
        for strategy, (plane, _) in strategies.items():
            delta = work["DELTA"]
            for y in range(0, shape[0], rows):
                stop = min(y + rows, shape[0])
                tile = planes[plane][y:stop] - work["MATCHED"][y:stop]
                if strategy == "linear_dark":
                    tile += (exposure - pivot) * planes["SLOPE"][y:stop]
                delta[y:stop] = tile
                residuals[strategy][y:stop] = np.maximum(residuals[strategy][y:stop], np.abs(tile))
            statistics = _stats(delta)
            worst_flat = 0.0
            for frame in flats[exposure]:
                good = np.empty(shape, dtype=bool)
                with frame.image() as image:
                    for y in range(0, shape[0], rows):
                        stop = min(y + rows, shape[0])
                        tile = image.rows(y, stop)
                        good[y:stop] = (raw_mask(tile, frame, config, y) & FATAL) == 0
                        work["RAW"][y:stop] = tile - work["MATCHED"][y:stop]
                matched = work["RAW"][good]
                alternative = matched - delta[good]
                baseline, corrected = float(np.median(matched)), float(np.median(alternative))
                if min(baseline, corrected) < sequence.budget.min_flat_signal_adu:
                    raise ValueError("withheld flat below the validation minimum signal")
                discrepancy = float(np.max(np.abs(matched / baseline - alternative / corrected)))
                worst_flat = max(worst_flat, discrepancy)
            reports[strategy].append(
                {
                    "exposure_s": exposure,
                    "dark_residual_adu": statistics,
                    "normalized_flat_max_absolute": worst_flat,
                }
            )
    slope, offset = planes["SLOPE"], planes["OFFSET"]
    diagnostics = {
        "electronic_offset_adu": _stats(offset - pivot * slope),
        "electronic_offset_parameter_sigma_adu": _stats(
            np.sqrt(
                np.maximum(
                    planes["VOFF"] - 2 * pivot * planes["COV"] + pivot**2 * planes["VSLOPE"], 0
                )
            )
        ),
        "dark_rate_adu_per_s": _stats(slope),
        "dark_rate_parameter_sigma_adu_per_s": _stats(np.sqrt(planes["VSLOPE"])),
        "temporal_variance_adu2": _stats(planes["TEMPVAR"]),
        "hot_pixel_count": int(np.count_nonzero(slope > sequence.hot_above_adu_per_s))
        if sequence.hot_above_adu_per_s is not None
        else None,
        "hot_threshold_adu_per_s": sequence.hot_above_adu_per_s,
        "temperature_c": next(iter(training.values()))[0].values["temp"],
        "matched_baseline": "mean of independent capped frames at each withheld exposure",
        "sequence_metadata": [
            {
                "set": label,
                "exposure_s": exposure,
                "frames": [
                    {"sha256": f.sha256, "start": f.start, "data_origin": f.origin} for f in frames
                ],
            }
            for label, groups in (
                ("fit", training),
                ("withheld_dark", withheld),
                ("withheld_flat", flats),
            )
            for exposure, frames in groups.items()
        ],
    }
    values = {
        s: Validation(
            exposures_s=tuple(withheld),
            max_dark_residual_adu=max(r["dark_residual_adu"]["max_absolute"] for r in checks),
            max_flat_fraction=max(r["normalized_flat_max_absolute"] for r in checks),
            measurements=tuple(checks),
        )
        for s, checks in reports.items()
    }
    planes.update({residual_plane(s): v for s, v in residuals.items()})
    return planes, diagnostics, values
