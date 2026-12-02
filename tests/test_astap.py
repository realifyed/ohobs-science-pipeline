"""ASTAP command contract and held-out verification."""

from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table
from astropy.time import Time
from astropy.wcs import WCS

from ohobs_pipeline import astap, astrometry
from ohobs_pipeline.config import Astrometry, astrometry_override, load_config
from ohobs_pipeline.quality import Source


@pytest.mark.parametrize("fallback", [False, True])
def test_astap_solve_and_independent_holdout(tmp_path, monkeypatch, fallback):
    shape = (100, 100)
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crpix = [51, 51]
    wcs.wcs.crval = [102, 10]
    wcs.wcs.cdelt = [-1 / 3600, 1 / 3600]
    points = [(x, y) for y in (12, 38, 62, 88) for x in (12, 38, 62, 88)]
    sources = [Source(x, y, 100 - i, 3, 0, None, 0) for i, (x, y) in enumerate(points)]
    ra, dec = wcs.pixel_to_world_values(*np.array(points).T)
    catalogue = tmp_path / "independent.ecsv"
    Table(
        {
            "source_id": range(len(ra)),
            "ra": ra,
            "dec": dec,
            "pmra": np.zeros(len(ra)),
            "pmdec": np.zeros(len(ra)),
            "ref_epoch": np.repeat(2016.0, len(ra)),
        }
    ).write(catalogue)
    settings = Astrometry.model_validate(
        {
            "backend": "astap",
            "astap_database_dir": tmp_path,
            "min_matches": 3,
            "max_rms_arcsec": 0.2,
            "pointing_radius_deg": 3,
            "scale_min": 0.9,
            "scale_max": 1.1,
            "catalogue": catalogue,
            "catalogue_independence_evidence": "known truth independent of the mock solver",
        }
    )
    monkeypatch.setattr(astap, "executable", lambda _: Path("mock-astap"))
    image = np.full(shape, 500.0)
    calls = []

    def run(args, timeout, cwd=None):
        assert "-wcs" in args and "-update" not in args
        assert args[args.index("-ra") + 1] == "6.8"
        assert args[args.index("-spd") + 1] == "100"
        assert args[args.index("-d") + 1] == str(tmp_path)
        pixels = fits.getdata(args[args.index("-f") + 1])
        calls.append(cwd.name)
        if len(calls) == 1:
            assert all(pixels[y, x] == 100 for x, y in points[::3])
            assert all(pixels[y, x] > 1000 for i, (x, y) in enumerate(points) if i % 3)
            if fallback:
                raise astap.AstapError("test raster failure")
        else:
            assert np.all(pixels == 500)
        # Reproduce the ASTAP header-only stream that carries image dimensions.
        header = fits.PrimaryHDU(np.zeros(shape), header=wcs.to_header()).header
        Path(args[args.index("-o") + 1]).with_suffix(".wcs").write_bytes(
            header.tostring().encode("ascii")
        )
        return "ASTAP solved"

    monkeypatch.setattr(astap, "_run", run)
    result = astrometry.solve(
        sources,
        shape,
        Time("2025-01-01"),
        settings,
        tmp_path / "stage",
        (102, 10),
        image=image,
    )
    assert result.report["independent_holdout"] is not fallback
    assert result.report["input_mode"] == ("image" if fallback else "centroid_raster")
    assert result.report["status"] == ("UNVERIFIED" if fallback else "VERIFIED")
    assert len(calls) == (2 if fallback else 1)


def test_astap_paths_probe_and_backend_override(tmp_path, monkeypatch):
    config = tmp_path / "observatory.yaml"
    config.write_text(
        "node: test\nastrometry:\n  backend: astap\n  astap_database_dir: db\n",
        encoding="utf-8",
    )
    settings = load_config(config).astrometry
    assert settings.astap_database_dir == tmp_path / "db"
    assert astrometry_override(settings, "local").astap_database_dir is None
    switched = astrometry_override(Astrometry(executable="solve-field"), "astap")
    assert switched.executable is None
    monkeypatch.setattr(astap, "executable", lambda _: Path("mock-astap"))
    with pytest.raises(astap.AstapError, match="database directory"):
        astap.probe(settings)
    (tmp_path / "db").mkdir()
    monkeypatch.setattr(astap, "_run", lambda *args: "ASTAP help -wcs")
    assert astap.probe(settings)["status"] == "AVAILABLE"


def test_astap_rejects_an_unsupported_platform(monkeypatch):
    settings = Astrometry(backend="astap", executable="astap_cli")
    monkeypatch.setattr(astap.sys, "platform", "unsupported")
    assert astap.executable(settings) is None
    with pytest.raises(astap.AstapError, match="supported on Windows and Linux"):
        astap.probe(settings)
