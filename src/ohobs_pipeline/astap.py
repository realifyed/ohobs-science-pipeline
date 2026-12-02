"""Headless, local ASTAP adapter with a centroid-only fitting input."""

import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from astropy.io import fits

from .config import Astrometry
from .quality import Source

SUPPORTED_PLATFORMS = ("win32", "linux")


class AstapError(ValueError):
    """ASTAP could not produce a usable candidate."""


def executable(settings: Astrometry) -> Path | None:
    if sys.platform not in SUPPORTED_PLATFORMS:
        return None
    if settings.executable:
        found = shutil.which(settings.executable)
        return Path(found).resolve() if found else None
    for name in ("astap_cli", "astap"):
        if found := shutil.which(name):
            return Path(found).resolve()
    if sys.platform == "win32":
        base = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "astap"
        candidates = (base / "astap_cli.exe", base / "astap.exe")
    else:
        candidates = (Path("/opt/astap/astap_cli"), Path("/opt/astap/astap"))
    return next((p.resolve() for p in candidates if p.is_file() and os.access(p, os.X_OK)), None)


def command(settings: Astrometry) -> Path:
    if sys.platform not in SUPPORTED_PLATFORMS:
        raise AstapError("ASTAP is supported on Windows and Linux")
    program = executable(settings)
    if program is None:
        raise AstapError("ASTAP executable unavailable")
    if settings.astap_database_dir is not None and not settings.astap_database_dir.is_dir():
        raise AstapError("configured ASTAP star database directory is unavailable")
    return program


def _run(args: list[str], timeout: int, cwd: Path | None = None) -> str:
    try:
        result = subprocess.run(args, cwd=cwd, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise AstapError("ASTAP timed out") from exc
    except OSError as exc:
        raise AstapError(f"ASTAP could not start: {exc}") from exc
    output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    if result.returncode:
        raise AstapError(f"ASTAP exit {result.returncode}: {output.strip()[-1000:]}")
    return output


def probe(settings: Astrometry) -> dict:
    program = command(settings)
    help_text = _run([str(program), "-h"], settings.timeout_s)
    if "astap" not in help_text.lower() or "-wcs" not in help_text:
        raise AstapError("ASTAP help probe did not advertise WCS output")
    return {
        "backend": "astap",
        "status": "AVAILABLE",
        "executable": str(program),
        "help_excerpt": help_text[:500],
    }


def raster(sources: list[Source], shape: tuple[int, int]) -> np.ndarray:
    """Render only fitting centroids in the same zero-based pixel coordinates."""
    image = np.full(shape, 100, dtype=np.float32)
    ordered = sorted(sources, key=lambda source: source.flux, reverse=True)
    for rank, source in enumerate(ordered):
        if not (0 <= source.x < shape[1] and 0 <= source.y < shape[0]):
            continue
        x, y = int(source.x), int(source.y)
        x0, x1 = max(0, x - 5), min(shape[1], x + 6)
        y0, y1 = max(0, y - 5), min(shape[0], y + 6)
        dx = np.arange(x0, x1) - source.x
        dy = np.arange(y0, y1) - source.y
        peak = 900 + 18000 * math.exp(-3 * rank / len(ordered))
        image[y0:y1, x0:x1] += peak * np.exp(-(dx[None, :] ** 2 + dy[:, None] ** 2) / 3.5)
    return image


def solve(
    program: Path,
    data: np.ndarray,
    settings: Astrometry,
    work: Path,
    pointing: tuple[float, float] | None,
    fov: float,
    *,
    downsample: int,
) -> Path:
    """Call ASTAP on a private FITS snapshot and normalize its header-only output."""
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=False)
    image = work / "input.fits"
    base = work / "solution"
    pixels = np.asarray(data, dtype=np.float32)
    valid = np.isfinite(pixels)
    if pixels.ndim != 2 or not np.any(valid):
        raise AstapError("ASTAP needs an image with finite pixels")
    if not np.all(valid):
        pixels = np.where(valid, pixels, np.median(pixels[valid]))
    fits.PrimaryHDU(pixels).writeto(image)
    args = [
        str(program),
        "-f",
        str(image),
        "-o",
        str(base),
        "-wcs",
        "-z",
        str(downsample),
        "-fov",
        f"{fov:.8g}",
        "-r",
        str((settings.pointing_radius_deg or 5) if pointing else 180),
    ]
    if pointing is not None:
        args.extend(("-ra", f"{pointing[0] / 15:.10g}", "-spd", f"{pointing[1] + 90:.10g}"))
    if settings.astap_database_dir is not None:
        args.extend(("-d", str(settings.astap_database_dir.resolve())))
    try:
        output = _run(args, settings.timeout_s, work)
    finally:
        image.unlink(missing_ok=True)
    (work / "stdout.txt").write_text(output, encoding="utf-8")
    candidate = base.with_suffix(".wcs")
    if not candidate.is_file() or candidate.stat().st_size > 1_048_576:
        raise AstapError("ASTAP did not write a bounded WCS header")
    try:
        # ASTAP can emit a FITS card stream that describes the input image but contains no pixels.
        header = fits.Header.fromstring(candidate.read_bytes().decode("ascii"))
        if "CTYPE1" not in header or "CTYPE2" not in header:
            raise ValueError("missing celestial axis definitions")
        result = work / "candidate.wcs"
        fits.PrimaryHDU(header=header).writeto(result, checksum=True)
    except (ValueError, OSError, fits.VerifyError) as exc:
        raise AstapError(f"ASTAP output is not a readable WCS header: {exc}") from exc
    return result
