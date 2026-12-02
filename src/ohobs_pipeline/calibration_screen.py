"""Whole-frame screening for automated calibration builds."""

import numpy as np

from .config import Config
from .dq import DQ, FATAL, characterized, raw_mask
from .ingest import Frame, Image
from .masters import CalibrationError

DEFECTS = int(DQ.BAD_PIXEL | DQ.HOT_PIXEL | DQ.DEAD_PIXEL)


def _tiles(shape: tuple[int, int]):
    height, width = shape
    rows = max(1, min(height, 262_144 // width))
    for start in range(0, height, rows):
        yield start, min(start + rows, height)


def screen_raw(frame: Frame, config: Config) -> tuple[dict, list[str]]:
    """Measure usable, saturated and nonlinear pixel fractions and flat degeneracy."""
    applicable = characterized(frame, config)
    saturation = applicable and config.detector.saturation is not None
    linearity = applicable and config.detector.linear_max is not None
    total = frame.shape[0] * frame.shape[1]
    usable = eligible = saturated = nonlinear = peak_count = 0
    low, peak = np.inf, -np.inf
    is_flat = frame.values["kind"] == "FLAT"
    with frame.image() as image:
        for start, stop in _tiles(frame.shape):
            data = image.rows(start, stop)
            dq = raw_mask(data, frame, config, start)
            good = (dq & FATAL) == 0
            usable += int(np.count_nonzero(good))
            observed = (dq & DEFECTS) == 0
            eligible += int(np.count_nonzero(observed))
            saturated += int(np.count_nonzero(observed & ((dq & int(DQ.SATURATED)) != 0)))
            nonlinear += int(np.count_nonzero(observed & ((dq & int(DQ.NONLINEAR_RESPONSE)) != 0)))
            if is_flat and np.any(good):
                values = data[good]
                low = min(low, float(values.min()))
                top = float(values.max())
                if top > peak:
                    peak, peak_count = top, 0
                if top == peak:
                    peak_count += int(np.count_nonzero(values == peak))

    metrics = {
        "unit": frame.values["unit"],
        "usable_fraction": usable / total,
        "saturated_fraction": saturated / eligible if saturation and eligible else None,
        "nonlinear_fraction": nonlinear / eligible if linearity and eligible else None,
        "saturation_limit": config.detector.saturation if saturation else None,
        "linearity_limit": config.detector.linear_max if linearity else None,
    }
    policy = config.calibration_screen
    reasons = []
    if policy.require_detector_limits and not (saturation and linearity):
        reasons.append("measured detector saturation and linearity limits unavailable")
    if saturation and eligible and saturated / eligible > policy.max_saturated_fraction:
        reasons.append("saturated fraction exceeds configured limit")
    if linearity and eligible and nonlinear / eligible > policy.max_nonlinear_fraction:
        reasons.append("nonlinear fraction exceeds configured limit")
    if usable / total < policy.min_usable_fraction:
        reasons.append("insufficient usable pixels")
    if is_flat:
        metrics["peak_code_fraction"] = peak_count / usable if usable else None
        if usable and low == peak:
            reasons.append("uniform flat")
        elif usable and peak_count / usable > (
            config.calibration.flat_peak_code_fraction_max or 0.99
        ):
            reasons.append("flat peak-code occupancy exceeds configured limit")
    return metrics, reasons


def _scratch(shape: tuple[int, int], config: Config) -> np.ndarray:
    size = shape[0] * shape[1]
    if size * 48 > config.memory_mib * 2**20:
        raise CalibrationError("calibration screening exceeds configured memory budget")
    return np.empty(size, dtype=np.float64)


def reference_noise(
    images: dict[str, Image], shape: tuple[int, int], config: Config
) -> float | None:
    """Median single-exposure offset noise including uncertainty in the master."""
    values = _scratch(shape, config)
    used = 0
    for start, stop in _tiles(shape):
        temporal = images["TEMPVAR"].rows(start, stop)
        variance = images["VAR"].rows(start, stop)
        combined = temporal + variance
        valid = (
            (images["DQ"].rows(start, stop) == 0)
            & np.isfinite(temporal)
            & (temporal > 0)
            & np.isfinite(variance)
            & (variance >= 0)
            & np.isfinite(combined)
        )
        noise = combined[valid]
        values[used : used + noise.size] = noise
        used += noise.size
    return float(np.sqrt(np.median(values[:used], overwrite_input=True))) if used else None


def screen_flat(
    frame: Frame, config: Config, images: dict[str, Image], noise: float | None
) -> tuple[dict, list[str]]:
    """Measure illumination after removing the independently matched offset."""
    values = _scratch(frame.shape, config)
    used = 0
    peak = 0.0
    regions = []
    with frame.image() as image:
        for start, stop in _tiles(frame.shape):
            raw = image.rows(start, stop)
            corrected = raw - images["DATA"].rows(start, stop)
            good = (
                ((raw_mask(raw, frame, config, start) & FATAL) == 0)
                & (images["DQ"].rows(start, stop) == 0)
                & np.isfinite(corrected)
            )
            signal = corrected[good]
            if signal.size:
                peak = max(peak, float(np.max(np.abs(signal))))
            for region, usable in zip(
                np.array_split(corrected, 4, axis=1), np.array_split(good, 4, axis=1), strict=True
            ):
                sample = region[usable]
                if sample.size:
                    regions.append(float(np.median(sample)))
            values[used : used + signal.size] = signal
            used += signal.size
    median = float(np.median(values[:used], overwrite_input=True)) if used else None
    if median is not None and not np.isfinite(median):
        median = None
    usable_fraction = used / values.size
    applicable = characterized(frame, config)
    read_noise, gain = config.detector.read_noise_e, config.detector.gain_e_per_adu
    noise_source = "matched_offset" if noise is not None else None
    if noise is None and applicable and read_noise:
        noise = (
            read_noise
            if frame.values["unit"] == "electron"
            else read_noise / gain
            if gain
            else None
        )
        if noise is not None:
            noise_source = "characterized_read_noise"
    snr = median / noise if median is not None and noise else None
    min_signal = config.detector.flat_min_signal if applicable else None
    reasons = []
    if usable_fraction < config.calibration_screen.min_usable_fraction:
        reasons.append("insufficient pixels after flat offset correction")
    if (
        median is None
        or median <= 0
        or (min_signal is not None and median < min_signal)
        or (noise is not None and median < noise * config.calibration_screen.min_flat_offset_snr)
    ):
        reasons.append("underexposed flat after offset correction")
    return {
        "offset_corrected_usable_fraction": usable_fraction,
        "offset_corrected_median": median,
        "offset_corrected_peak_absolute": peak if used else None,
        "regional_median_range_fraction": (max(regions) - min(regions)) / median
        if regions and median is not None and median > 0
        else None,
        "linearity_limit": config.detector.linear_max if applicable else None,
        "saturation_limit": config.detector.saturation if applicable else None,
        "offset_noise": noise,
        "offset_noise_source": noise_source,
        "offset_signal_to_noise": snr if snr is not None and np.isfinite(snr) else None,
        "minimum_flat_signal": min_signal,
    }, reasons
