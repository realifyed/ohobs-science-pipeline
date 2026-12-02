"""Run software validation and isolated observational/synthetic commissioning."""

import argparse
import html
import json
import os
import platform
import shutil
import subprocess
import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from astropy.utils import iers

from ohobs_pipeline.integrity import digest
from scripts.commissioning_real import astrometry, audit, readiness, snapshot, write_csv
from scripts.commissioning_synthetic import synthetic


class Run:
    def __init__(self, root, project, args):
        self.root = root
        self.project = project
        self.key = os.environ.get("OSP_ASTROMETRY_API_KEY")
        self.has_key = bool(self.key)
        self.status = {}
        self.commands = {}
        self.finished = set()
        self.env = os.environ.copy()
        self.env["PYTHONPATH"] = str(project)
        self.env.pop("OSP_ASTROMETRY_API_KEY", None)
        self.env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        self.env["PYTHONUTF8"] = "1"
        self.env["OPENBLAS_NUM_THREADS"] = "1"
        self.env["OMP_NUM_THREADS"] = "1"
        if args.offline:
            self.env["PIP_NO_INDEX"] = "1"
            if args.wheelhouse:
                self.env["PIP_FIND_LINKS"] = args.wheelhouse.as_uri()
        for folder in ("real", "synthetic", "reports", "checksums", "logs"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        checkpoint = root / "reports/checkpoint.json"
        if checkpoint.exists():
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            self.status, self.commands = saved["status"], saved["commands"]
            self.finished = set(saved["finished"])

    def json(self, path, value):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(value, indent=2, allow_nan=False, default=str) + "\n"
        self.write(path, text)

    def write(self, path, text):
        file = self.root / path
        if self.key:
            text = text.replace(self.key, "<redacted>")
        temp = file.with_suffix(file.suffix + ".tmp")
        temp.write_text(text, encoding="utf-8")
        temp.replace(file)

    def table(self, path, title, fields, rows):
        def cell(value, tag):
            return f"<{tag}>{html.escape(str(value))}</{tag}>"

        body = "<tr>" + "".join(cell(field, "th") for field in fields) + "</tr>"
        body += "".join(
            "<tr>" + "".join(cell(row.get(field, ""), "td") for field in fields) + "</tr>"
            for row in rows
        )
        self.write(
            path,
            f"<!doctype html><meta charset='utf-8'><title>{html.escape(title)}</title>"
            "<style>body{font:16px system-ui;margin:2rem}td,th{padding:.5rem;border:1px solid #aaa;"
            "text-align:left;overflow-wrap:anywhere}table{border-collapse:collapse}</style>"
            f"<h1>{html.escape(title)}</h1><table>{body}</table>\n",
        )

    def record(self, name, status, evidence):
        self.status[name] = {"stage": name, "status": status, "evidence": evidence}
        print(f"{status:10} {name}", flush=True)

    def checkpoint(self):
        self.json(
            "reports/checkpoint.json",
            {"status": self.status, "commands": self.commands, "finished": sorted(self.finished)},
        )

    def command(self, name, arguments, *, expected=0, required=True, timeout=1200):
        argv = [sys.executable, *arguments]
        env = self.env.copy()
        if name == "solve-online" and self.key:
            env["OSP_ASTROMETRY_API_KEY"] = self.key
        start = perf_counter()
        log = f"logs/{name}.log"
        code = None
        try:
            result = subprocess.run(
                argv,
                cwd=self.project,
                env=env,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
            code = result.returncode
            output = result.stdout + "\n--- stderr ---\n" + result.stderr
        except subprocess.TimeoutExpired as exc:
            output = f"Timed out after {timeout}s\n{exc.stdout!r}\n{exc.stderr!r}"
        self.write(log, output)
        self.commands[name] = {
            "arguments": argv,
            "exit_code": code,
            "expected": expected,
            "seconds": round(perf_counter() - start, 3),
            "log": log,
        }
        self.checkpoint()
        if code != expected and required:
            raise RuntimeError(f"{name} exited {code}, expected {expected}; see {log}")
        return code == expected

    def stage(self, name, action):
        if name in self.finished:
            print(f"Reusing completed stage: {name}", flush=True)
            return
        self.status.pop(name, None)
        start = perf_counter()
        print(f"Running {name}", flush=True)
        try:
            action()
        except Exception:  # noqa: BLE001 — report a failed stage and continue independent checks.
            log = f"logs/{name.replace(' ', '-')}.error.log"
            self.write(log, traceback.format_exc())
            self.record(name, "FAIL", log)
        else:
            self.status.setdefault(name, {"stage": name, "status": "PASS", "evidence": "completed"})
            if self.status[name]["status"] == "PASS":
                self.finished.add(name)
        self.status[name]["seconds"] = round(perf_counter() - start, 3)
        self.checkpoint()

    def report(self):
        rows = list(self.status.values())
        self.json("reports/summary.json", {"stages": rows, "commands": self.commands})
        self.table(
            "reports/summary.html",
            "OSP commissioning results",
            ("stage", "status", "evidence"),
            rows,
        )
        write_csv(self.root / "reports/test-matrix.csv", rows)
        lines = ["# OSP commissioning results", ""]
        lines.extend(f"- **{r['status']}** · {r['stage']} — {r['evidence']}" for r in rows)
        self.write("reports/summary.md", "\n".join(lines) + "\n")
        self.write(
            "reports/limitations.md",
            "# Limitations\n\n"
            + "\n".join(
                f"- {r['stage']} ({r['status']}) — {r['evidence']}"
                for r in rows
                if r["status"] != "PASS"
            )
            + "\n\nERR is a conditional marginal uncertainty. Shared calibrator covariance, detector "
            "drift and the low-signal plug-in bias limit its interpretation. Raw QC reports "
            "diagnostics in input units. The injected synthetic WCS exercises acceptance and publication.\n",
        )
        self.write(
            "reports/command-log.txt",
            "\n".join(json.dumps(v) for v in self.commands.values()) + "\n",
        )
        manifest = {
            p.relative_to(self.root).as_posix(): digest(p)
            for p in sorted(self.root.rglob("*"))
            if p.is_file() and p != self.root / "checksums/outputs.json"
        }
        self.json("checksums/outputs.json", manifest)


def software(run, args):
    from importlib.metadata import version

    run.command(
        "imports-and-cli",
        [
            "-c",
            (
                "import ohobs_pipeline, ohobs_sim; "
                "from ohobs_pipeline.cli import main; raise SystemExit(main(['doctor']))"
            ),
        ],
    )
    run.command("source-cli-help", ["-m", "ohobs_pipeline", "--help"])
    run.json(
        "reports/environment.json",
        {
            "platform": platform.platform(),
            "python": sys.version,
            "workers": args.workers,
            "seed": args.seed,
            "versions": {
                p: version(p)
                for p in (
                    "ohobs-science-pipeline",
                    "ohobs-science-sim",
                    "numpy",
                    "scipy",
                    "astropy",
                )
            },
        },
    )
    log = run.root / "reports/software-verification.json"
    run.command(
        "release-verification",
        ["scripts/verify_repository.py", "--output", str(log)],
        required=False,
        timeout=1800,
    )
    records = json.loads(log.read_text(encoding="utf-8")) if log.exists() else []
    passed = [r for r in records if r["exit_code"] == 0]
    pytest = next((r for r in records if "-m pytest" in r["command"]), None)
    if pytest:
        run.record(
            "automated source tests",
            "PASS" if pytest["exit_code"] == 0 else "FAIL",
            pytest["stdout"].strip().splitlines()[-1]
            if pytest["stdout"].strip()
            else pytest["stderr"],
        )
    verification = run.commands["release-verification"]["exit_code"]
    if verification != 0:
        last = records[-1] if records else {}
        error = last.get("stderr", "") + last.get("stdout", "")
        if args.offline and "No matching distribution" in error:
            run.record(
                "software installation and packaging",
                "BLOCKED",
                "offline wheelhouse missing dependencies",
            )
        else:
            raise RuntimeError(
                "software verification failed; see reports/software-verification.json and logs"
            )
    else:
        run.record(
            "software installation and packaging",
            "PASS",
            {"checks": len(passed), "transcript": log.name},
        )


def real_track(run, args, initial):
    rows, config, counts = audit(run, args.data_root, initial, args.real_config)
    bad = [r for r in rows if not r["readable"]]
    flagged = [r for r in rows if r.get("flat_screen_reject")]
    run.record(
        "real observation ingestion",
        "FAIL" if bad else "PASS",
        {
            "counts": counts,
            "unreadable": len(bad),
            "flat_screen_rejections": len(flagged),
            "rejected_filters": [r.get("filter") for r in flagged],
        },
    )
    matrix = readiness(run, rows, config)
    if matrix:
        representative = matrix[0]
        # Use the unmodified observational metadata, then exercise the production dry run.
        policies = config.model_dump(mode="json", exclude_none=True)
        policies["work_dir"] = "dry-run-work"
        config_file = run.root / "real/calibration-diagnostic.yaml"
        run.json("real/calibration-diagnostic.yaml", policies)
        run.command(
            "real-reduction-dry-run",
            [
                "-m",
                "ohobs_pipeline",
                "reduce",
                str(args.data_root / representative["path"]),
                "--config",
                str(config_file),
                "--dry-run",
            ],
            expected=1,
        )
        assert not (run.root / "real/dry-run-work/products").exists()
    incomplete = sum(not row["can_reduce"] for row in matrix)
    run.record(
        "real calibration readiness",
        "PASS" if matrix else "BLOCKED",
        {
            "lights_assessed": len(matrix),
            "blocked_lights": incomplete,
            "verdict": "candidate screening only; see per-light matrix",
        },
    )
    if incomplete or not matrix:
        run.record(
            "real science calibration", "BLOCKED", "missing required real calibrations or metadata"
        )
    if any(row["can_reduce"] for row in matrix):
        run.record(
            "real science calibration",
            "NOT TESTED",
            "candidate frames require operator qualification",
        )


def experiments(run, args):
    for name, entry in (
        ("controlled-wcs", "scripts/smoke_api.py"),
        ("independent-reference", "benchmarks/commission_reference.py"),
    ):
        destination = run.root / "synthetic" / name
        archive_partial(destination)
        run.command(name, [entry, str(destination)])
        run.record(name, "PASS", f"logs/{name}.log")
    run.command("uncertainty-experiment", ["benchmarks/uncertainty_commission.py"])
    run.record(
        "low-signal and shared-calibrator comparison", "PASS", "logs/uncertainty-experiment.log"
    )
    if args.live_gaia:
        result = run.command(
            "public-gaia-cache",
            ["scripts/test_gaia_live.py", str(run.root / "real/public-gaia-cache")],
            required=False,
        )
        run.record(
            "public Gaia TAP and cache replay",
            "PASS" if result else "BLOCKED",
            "logs/public-gaia-cache.log",
        )
    else:
        run.record(
            "public Gaia TAP and cache replay",
            "SKIPPED",
            "enable --live-gaia for the public reference field",
        )


def archive_partial(path):
    if path.exists() and any(path.iterdir()):
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        path.rename(path.with_name(f"{path.name}-previous-{stamp}"))


def full_resolution(run, args):
    import psutil

    available = psutil.virtual_memory().available // 2**20
    free = shutil.disk_usage(run.root).free // 2**20
    budget = {"available_mib": available, "free_disk_mib": free}
    if available < 4096 or free < 4096:
        run.record(
            "full-resolution synthetic processing",
            "BLOCKED",
            {
                **budget,
                "reason": "4 GiB available RAM and disk required for the full-resolution benchmark",
            },
        )
    elif not args.full_resolution:
        run.record("full-resolution synthetic processing", "SKIPPED", "enable --full-resolution")
    else:
        output = run.root / "synthetic/full-resolution"
        archive_partial(output)
        run.command("full-resolution", ["benchmarks/full_resolution_recovery.py", str(output)])
        run.record("full-resolution synthetic processing", "PASS", "logs/full-resolution.log")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--data-root", required=True, type=Path)
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--real-config", type=Path)
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--workers", type=int, default=2, choices=range(1, 9))
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--live-astrometry", action="store_true")
    parser.add_argument("--live-gaia", action="store_true")
    parser.add_argument("--full-resolution", action="store_true")
    parser.add_argument("--resume", action="store_true", help="reuse an existing timestamped run")
    args = parser.parse_args()
    if args.offline and (args.live_astrometry or args.live_gaia):
        parser.error("offline mode cannot use live astronomy services")
    for name in ("project_root", "data_root", "output_root", "real_config", "wheelhouse"):
        if value := getattr(args, name):
            setattr(args, name, value.resolve())
    if not args.data_root.is_dir() or not (args.project_root / "pyproject.toml").is_file():
        parser.error("provide an existing raw-data directory and OSP checkout")
    if args.output_root.is_relative_to(args.data_root) or args.data_root.is_relative_to(
        args.output_root
    ):
        parser.error("raw and output directories must be disjoint")
    if args.real_config and not args.real_config.is_file():
        parser.error("real config does not exist")
    if args.wheelhouse and not args.wheelhouse.is_dir():
        parser.error("wheelhouse does not exist")
    if args.seed < 0:
        parser.error("seed must be nonnegative")
    return args


def main():
    args = parse_args()
    root = (
        args.output_root
        if args.resume
        else args.output_root / datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    )
    if args.resume and not (root / "reports/run-parameters.json").is_file():
        raise SystemExit("resume requires a timestamped run with saved parameters")
    if not args.resume:
        root.mkdir(parents=True, exist_ok=False)
    run = Run(root, args.project_root, args)
    print(f"Commissioning output: {root}", flush=True)
    params = {
        k: str(v) if isinstance(v, Path) else v
        for k, v in vars(args).items()
        if k not in {"resume", "output_root"}
    }
    if (
        args.resume
        and json.loads((root / "reports/run-parameters.json").read_text(encoding="utf-8")) != params
    ):
        raise SystemExit("resume parameters differ from the original run")
    run.json("reports/run-parameters.json", params)
    iers.conf.auto_download = False
    os.environ.update({"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"})
    before = root / "checksums/raw-sha256-before.txt"
    initial = (
        json.loads(before.read_text(encoding="utf-8"))
        if args.resume and before.exists()
        else snapshot(args.data_root, before)
    )
    try:
        if not initial:
            raise ValueError("no FITS files discovered")
        run.stage("software installation and packaging", lambda: software(run, args))
        run.stage("observational inventory and matching", lambda: real_track(run, args, initial))

        def raw_diagnostics():
            for name in ("qc", "astrometry"):
                archive_partial(root / "real" / name)
            rows = json.loads((root / "real/real-data-inventory.json").read_text(encoding="utf-8"))
            astrometry(run, args, rows)

        def synthetic_track():
            previous = [
                p
                for p in (root / "synthetic").iterdir()
                if not p.name.startswith(
                    ("controlled-wcs", "independent-reference", "full-resolution")
                )
            ]
            if previous:
                archive = root / (
                    "synthetic-previous-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
                )
                archive.mkdir()
                for path in previous:
                    path.rename(archive / path.name)
            synthetic(run, args)

        run.stage("observational diagnostics", raw_diagnostics)
        run.stage("synthetic science and recovery", synthetic_track)
        run.stage("independent scientific validation", lambda: experiments(run, args))
        run.stage("full-resolution synthetic processing", lambda: full_resolution(run, args))
        run.record(
            "cross-platform status",
            "NOT TESTED",
            f"this run used {sys.platform}; other platforms need their own run",
        )
    except KeyboardInterrupt:
        run.record("runner interruption", "FAIL", "resume this timestamped directory")
        return 130
    finally:
        try:
            final = snapshot(args.data_root, root / "checksums/raw-sha256-after.txt")
            run.record(
                "raw data integrity",
                "PASS" if initial and final == initial else "FAIL",
                {
                    "files_before": len(initial),
                    "files_after": len(final),
                    "changed_or_missing": sorted(p for p in initial if initial[p] != final.get(p)),
                    "added": sorted(final.keys() - initial.keys()),
                },
            )
        except OSError as exc:
            run.record("raw data integrity", "FAIL", str(exc))
        run.checkpoint()
        run.report()
    return int(any(r["status"] == "FAIL" for r in run.status.values()))


if __name__ == "__main__":
    raise SystemExit(main())
