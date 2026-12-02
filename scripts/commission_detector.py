"""Build a read-only FITS inventory and screening-only detector characterization."""

import argparse
import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from astropy.io import fits

from ohobs_pipeline.ingest import discover, inspect_frame, open_fits
from ohobs_pipeline.integrity import digest, versions

PRIMARY_FIELDS = (
    "OBJECT",
    "FILTER",
    "INSTRUME",
    "READOUTM",
    "GAIN",
    "OFFSET",
    "CCD-TEMP",
    "XBINNING",
    "YBINNING",
    "XPIXSZ",
    "YPIXSZ",
    "BITPIX",
    "BZERO",
    "BSCALE",
    "BUNIT",
    "EXPTIME",
    "DATE-OBS",
    "TELESCOP",
    "FOCALLEN",
)
STRIDE = 16


def snapshot(root):
    return {
        p.relative_to(root).as_posix(): {"size": p.stat().st_size, "sha256": digest(p)}
        for p in discover(root)
    }


def summaries(values):
    finite = np.asarray(values)[np.isfinite(values)]
    return (
        dict(
            zip(
                ("p05", "median", "p95"),
                np.quantile(finite, [0.05, 0.5, 0.95]).tolist(),
                strict=True,
            )
        )
        if finite.size
        else None
    )


def fit_profile(groups, flats):
    times = np.array(sorted(groups))
    if len(times) < 3 or any(len(group) < 5 for group in groups.values()):
        return {"status": "INSUFFICIENT_EXPOSURE_GROUPS"}
    matrices = []
    heldout = []
    frame_medians = []
    for t in times:
        ordered = sorted(groups[t], key=lambda r: (r[0], r[1]))
        n = max(1, len(ordered) // 5)
        train, test = ordered[:-n], ordered[-n:]
        matrices.append(np.mean([r[2] for r in train], axis=0))
        heldout.append(test)
        frame_medians.append(
            {
                "exposure_s": float(t),
                "fit": [r[1] for r in train],
                "holdout": [r[1] for r in test],
                "frame_median_adu": summaries([np.nanmedian(r[2]) for r in ordered]),
            }
        )
    design = np.column_stack((np.ones(len(times)), times))
    raw_means = np.stack(matrices)
    coefficients = np.linalg.lstsq(design, raw_means.reshape(len(times), -1), rcond=None)[0]
    intercept, slope = coefficients.reshape((2, *raw_means.shape[1:]))
    for level, (t, test) in enumerate(zip(times, heldout, strict=True)):
        reference = intercept + t * slope
        delta = np.stack([r[2] - reference for r in test])
        frame_medians[level]["withheld_mean_residual_adu"] = summaries(np.mean(delta, axis=0))
        frame_medians[level]["withheld_temporal_sd_adu"] = (
            summaries(np.std(delta, ddof=1, axis=0)) if len(test) > 1 else None
        )
    sensitivity = []
    for label, (exposure, checksum, raw) in sorted(flats.items()):
        signal = raw - (intercept + exposure * slope)
        normalizer = np.nanmedian(signal)
        if not np.isfinite(normalizer) or normalizer <= 5:
            continue
        sensitivity.append(
            {
                "filter": label,
                "sha256": checksum,
                "exposure_s": exposure,
                "median_signal_adu": float(normalizer),
                "normalized_response_absolute_delta": {
                    str(shift): summaries(
                        np.abs((signal + shift) / (normalizer + shift) - signal / normalizer)
                    )
                    for shift in (-5, -1, 1, 5)
                },
            }
        )
    return {
        "status": "ESTIMATED_ONLY",
        "sample_stride_yx": [STRIDE, STRIDE],
        "estimated_intercept_adu": summaries(intercept),
        "estimated_effective_slope_adu_per_s": summaries(slope),
        "sampled_row_median_offset_adu": summaries(np.nanmedian(intercept, axis=1)),
        "sampled_column_median_offset_adu": summaries(np.nanmedian(intercept, axis=0)),
        "exposure_groups": frame_medians,
        "sensitivity_scenarios": sensitivity,
        "validated_short_exposure_range": None,
        "short_extrapolation_error_bound_adu": None,
        "physical_gain_e_per_adu": None,
        "read_noise_e": None,
        "physical_dark_rate_e_per_s": None,
        "linearity_limit_adu": None,
        "saturation_limit_adu": None,
        "validated_strategies": [],
        "limitations": [
            "Sampling can miss isolated defects and columns.",
            "Within-time chronological holdouts assess repeatability only at measured durations.",
            "Temporal spread includes readout, dark and electronic effects.",
            "Uniform offset scenarios are sensitivity examples, not measured error bounds.",
            "Flat illumination stability and HDR photon transfer are unestablished.",
        ],
    }


def run(source, output):
    source, output = source.resolve(strict=True), output.resolve()
    if not source.is_dir() or output.is_relative_to(source):
        raise ValueError("output must be outside the original FITS tree")
    output.mkdir(parents=True, exist_ok=False)
    before = snapshot(source)
    if not before:
        raise ValueError("no FITS files found")
    write = lambda name, value: (output / (name + ".json")).write_text(
        json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    write("before", before)
    inventory, groups, flats = [], defaultdict(lambda: defaultdict(list)), defaultdict(dict)
    counts = Counter()
    for path, record in before.items():
        row = {"path": path, **record}
        try:
            frame = inspect_frame(source / path)
            if frame.sha256 != record["sha256"]:
                raise ValueError("FITS changed after snapshot")
            values = frame.values
            headers = {k: frame.header.get(k) for k in PRIMARY_FIELDS}
            kind = values["kind"]
            with open_fits(frame.path) as hdus:
                hdu_count = len(hdus)
            with frame.image() as image:
                sample = np.concatenate(
                    [
                        image.rows(y, min(y + 128, frame.shape[0]))[::STRIDE, ::STRIDE].copy()
                        for y in range(0, frame.shape[0], 128)
                    ]
                )
            key = (
                tuple(
                    values[k]
                    for k in (
                        "camera",
                        "model",
                        "readout",
                        "gain",
                        "offset",
                        "bin_x",
                        "bin_y",
                        "roi_x",
                        "roi_y",
                        "unit",
                    )
                )
                + frame.shape
            )
            finite = sample[np.isfinite(sample)]
            row.update(
                header=headers,
                shape=frame.shape,
                hdu_count=hdu_count,
                kind=kind,
                missing=[k for k, v in values.items() if v is None],
                sampled_signal=summaries(finite),
                sampled_peak_fraction=float(np.mean(finite == finite.max()))
                if finite.size
                else None,
            )
            counts[kind or "UNKNOWN"] += 1
            row["status"] = (
                "SCREENED"
                if finite.size and not (kind == "FLAT" and finite.min() == finite.max())
                else "INVALID_SAMPLE"
            )
            if kind == "DARK" and values["exposure"] and np.all(np.isfinite(sample)):
                groups[key][values["exposure"]].append((frame.start or "", frame.sha256, sample))
            if kind == "FLAT" and values["exposure"] and row["status"] == "SCREENED":
                flats[key].setdefault(
                    str(values["filter"]), (values["exposure"], frame.sha256, sample)
                )
        except (OSError, ValueError, fits.VerifyError) as exc:
            row.update(status="ERROR", error=str(exc))
        inventory.append(row)
    after = snapshot(source)
    write("after", after)
    write("inventory", inventory)
    if after != before:
        raise ValueError("original FITS path or content changed during the audit")
    products_estimate = sum(
        int(np.prod(r["shape"])) * 18 for r in inventory if r.get("kind") == "LIGHT"
    )
    write(
        "summary",
        {
            "frames": dict(counts),
            "path_and_content_integrity": True,
            "duplicate_contents": sum(
                n - 1 for n in Counter(r["sha256"] for r in before.values()).values()
            ),
            "science_plane_bytes_estimate": products_estimate,
            "free_output_bytes": shutil.disk_usage(output).free,
        },
    )
    write(
        "detector-profile",
        {
            "schema_version": 1,
            "software": versions(),
            "profile_purpose": "commissioning estimates only",
            "groups": [
                {"configuration": key, **fit_profile(value, flats[key])}
                for key, value in groups.items()
            ],
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.source, args.output)
