"""SQLite job checkpoints and bounded, isolated per-exposure workers."""

import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import closing
from pathlib import Path
from time import perf_counter

from astropy.io import fits

from .astrometry import external_inputs
from .automatic_calibration import CalibrationPlanner, inventory
from .config import astrometry_override, load_config
from .events import Events
from .ingest import discover as discover  # noqa: PLC0414
from .integrity import digest, identity, object_id, read_json, versions, write_json
from .products import validate_product


def connect(work: Path) -> sqlite3.Connection:
    work.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(work / "jobs.sqlite3", timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS job (
          id TEXT PRIMARY KEY, config TEXT NOT NULL, config_digest TEXT NOT NULL,
          source TEXT NOT NULL, definition TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS task (
          job TEXT, path TEXT, checksum TEXT, state TEXT, outcome TEXT,
          PRIMARY KEY (job, path)
        );
    """)
    return db


def _registry_fingerprint(work: Path) -> str:
    manifests = (work / "masters").glob("*/manifest.json")
    return identity(
        sorted((p.parent.name, digest(p)) for p in manifests if not p.parent.name.startswith("."))
    )


def create_job(
    source: Path,
    config_path: Path,
    dark: str | None = None,
    flat: str | None = None,
    revision: str = "",
    dry_run: bool = False,
    *,
    astrometry_backend: str | None = None,
    allow_online: bool = False,
    allow_image_upload: bool = False,
) -> dict:
    config_path = config_path.resolve(strict=True)
    config_hash = digest(config_path)
    source = source.resolve(strict=True)
    if not source.is_dir():
        raise ValueError("batch input must be a directory")
    config = load_config(config_path)
    overrides = {
        "backend": astrometry_backend,
        "allow_online": allow_online,
        "allow_image": allow_image_upload,
    }
    config = config.model_copy(
        update={
            "astrometry": astrometry_override(
                config.astrometry,
                astrometry_backend,
                allow_online=allow_online,
                allow_image=allow_image_upload,
            )
        }
    )
    if config.work_dir.resolve() == source:
        raise ValueError("work directory and batch input must be different directories")
    dark = dark if dark is not None else config.master_dark_id
    snapshot, lights, calibrations, entries = inventory(source, config)
    if not (snapshot or calibrations or entries):
        raise ValueError("no FITS inputs")
    planner = CalibrationPlanner(config, entries, dry_run)
    planner.screen(calibrations)
    calibration_plan = planner.plan(lights, dark, flat)
    master_actions = calibration_plan.pop("master_actions")
    if config_hash != digest(config_path):
        raise ValueError("job configuration changed during planning")
    definition = {
        "input": snapshot,
        "config": config.processing_definition(),
        "dark": dark,
        "flat": flat,
        "calibration_plan": calibration_plan,
        "astrometry_inputs": external_inputs(config.astrometry),
        "astrometry_overrides": overrides,
        "software": versions(),
        "revision": revision,
    }
    job = identity(definition)
    calibration_plan["master_actions"] = master_actions
    if dry_run:
        return {
            "id": job,
            "count": len(snapshot),
            "status": "DRY_RUN",
            "dark_by_path": {
                path: choice["dark"]
                for path, choice in calibration_plan["exposures"].items()
                if "dark" in choice
            },
            "calibration": calibration_plan,
        }
    with closing(connect(config.work_dir)) as db, db:
        db.execute(
            "INSERT OR IGNORE INTO job VALUES (?,?,?,?,?)",
            (job, str(config_path), config_hash, str(source), json.dumps(definition)),
        )
        db.executemany(
            "INSERT OR IGNORE INTO task VALUES (?,?,?,'PENDING',NULL)",
            ((job, path, checksum) for path, checksum in snapshot),
        )
    return run_job(config.work_dir, job)


def _run_worker(
    path: str, expected: str, config_path: str, timeout: int, memory_mib: int, definition: dict
) -> tuple[str, dict]:
    started = perf_counter()
    try:
        args = [
            sys.executable,
            "-m",
            "ohobs_pipeline",
            "reduce",
            path,
            "--config",
            config_path,
            "--memory-limit",
            str(memory_mib),
            "--revision",
            definition["revision"],
            "--expected-input",
            expected,
        ]
        dark = definition.get("dark_by_path", {}).get(path, definition["dark"])
        flat = definition["flat"]
        if (plan := definition.get("calibration_plan")) is not None:
            choice = plan["exposures"].get(path)
            if choice is None:
                return "QUARANTINED", {
                    "state": "QUARANTINED",
                    "type": "FitsError",
                    "stage": "ingestion",
                    "reason": "; ".join(plan["frames"][path]["reasons"]),
                }
            if choice["status"] != "READY":
                return "FAILED", {
                    "state": "FAILED",
                    "type": "CalibrationError",
                    "stage": "calibration",
                    "reason": choice["reason"],
                }
            dark, flat = choice["dark"], choice["flat"]
            registry = Path(definition["config"]["work_dir"]) / "masters"
            for identifier in {dark, flat, choice["flat_dark"], *choice.get("flat_offsets", [])} - {
                None
            }:
                manifest = registry / object_id(identifier) / "manifest.json"
                if digest(manifest) != plan["master_manifests"][identifier]:
                    raise ValueError(f"master manifest changed after batch planning: {identifier}")
            args.append("--batch-quality")
        if dark:
            args.extend(("--dark", dark))
        if flat:
            args.extend(("--flat", flat))
        if definition.get("job_id"):
            args.extend(("--job-id", definition["job_id"]))
        overrides = definition.get("astrometry_overrides", {})
        if overrides.get("backend"):
            args.extend(("--astrometry-backend", overrides["backend"]))
        if overrides.get("allow_online"):
            args.append("--allow-online")
        if overrides.get("allow_image"):
            args.append("--allow-image-upload")
        env = {
            **os.environ,
            "OPENBLAS_NUM_THREADS": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
        }
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=env,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode == 0:
            report = json.loads(proc.stdout)
            if plan is not None and report.get("path"):
                qc_path = Path(report["path"]).with_name("qc.json")
                qc = read_json(qc_path)
                report["quality_measurements"] = {k: v for k, v in qc.items() if k != "sources"}
                report["quality_report"] = str(qc_path)
        else:
            lines = proc.stderr.strip().splitlines()
            try:
                report = json.loads(lines[-1]) if lines else {}
            except ValueError:
                report = {}
            report.update({"returncode": proc.returncode, "stderr_tail": proc.stderr[-4000:]})
        report["duration_s"] = perf_counter() - started
        return report.get("state", "FAILED"), report
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return "FAILED", {
            "error": str(exc),
            "kind": type(exc).__name__,
            "duration_s": perf_counter() - started,
        }


def run_job(work: Path, job: str, *, retry: bool = False) -> dict:
    job = object_id(job)
    with closing(connect(work)) as db:
        row = db.execute(
            "SELECT config, config_digest, definition FROM job WHERE id=?", (job,)
        ).fetchone()
        if row is None:
            raise ValueError(f"unknown job {job}")
        config_path, expected, definition_json = row
        if digest(Path(config_path)) != expected:
            raise ValueError("job configuration changed; create a new job")
        config = load_config(Path(config_path))
        definition = json.loads(definition_json)
        config = config.model_copy(
            update={
                "astrometry": astrometry_override(
                    config.astrometry, **definition.get("astrometry_overrides", {})
                )
            }
        )
        if versions() != definition["software"] or (
            "calibration_plan" not in definition
            and _registry_fingerprint(work) != definition["registry"]
        ):
            raise ValueError("job master registry or software changed; create a new job")
        if external_inputs(config.astrometry) != definition.get("astrometry_inputs"):
            raise ValueError("job astrometry inputs changed; create a new job")
        worker_budget = config.memory_mib // config.workers
        if worker_budget < 16:
            raise ValueError("per-worker memory budget must be at least 16 MiB")
        # A database write transaction guards the reset and worker claims. An
        # OS-held file lock spanning execution allows recovery after process death.
        from .job_lock import job_lock

        with job_lock(work / (job + ".lock")):
            events = Events(work, "batch", job_id=job)
            events.emit("batch_started", workers=config.workers, retry=retry)
            with db:
                recovered = db.execute(
                    "UPDATE task SET state='PENDING' WHERE job=? AND state='VALIDATING'", (job,)
                ).rowcount
                retries = 0
                if retry:
                    retries = db.execute(
                        "UPDATE task SET state='PENDING' WHERE job=? AND state='FAILED'", (job,)
                    ).rowcount
            events.emit("checkpoint_recovery", interrupted=recovered, retry_queued=retries)
            worker_definition = {**definition, "job_id": job}
            with ThreadPoolExecutor(max_workers=config.workers) as pool:
                active: dict[Future[tuple[str, dict]], tuple[str, str]] = {}
                while True:
                    with db:
                        rows = db.execute(
                            "SELECT path, checksum FROM task WHERE job=? AND "
                            "state='PENDING' ORDER BY path LIMIT ?",
                            (job, config.workers - len(active)),
                        ).fetchall()
                        db.executemany(
                            "UPDATE task SET state='VALIDATING' WHERE job=? AND path=?",
                            ((job, path) for path, _ in rows),
                        )
                    for path, checksum in rows:
                        events.emit("frame_dispatched", frame_sha256=checksum)
                        future = pool.submit(
                            _run_worker,
                            path,
                            checksum,
                            config_path,
                            config.worker_timeout_s,
                            worker_budget,
                            worker_definition,
                        )
                        active[future] = (path, checksum)
                    if not active:
                        break
                    ready, _ = wait(active, return_when=FIRST_COMPLETED)
                    with db:
                        for future in ready:
                            state, report = future.result()
                            report["job"] = job
                            path, checksum = active.pop(future)
                            db.execute(
                                "UPDATE task SET state=?,outcome=? WHERE job=? AND path=?",
                                (state, json.dumps(report), job, path),
                            )
                            events.emit(
                                "frame_result",
                                frame_sha256=checksum,
                                state=state,
                                duration_s=report.get("duration_s"),
                                exit_code=report.get("returncode"),
                                product_id=report.get("id"),
                            )
            result = job_info(work, job)
            if "report" in result:
                path = Path(result["report"])
                path.parent.mkdir(parents=True, exist_ok=True)
                temporary = path.with_suffix(".tmp")
                write_json(temporary, result)
                temporary.replace(path)
            events.emit("batch_finished", counts=result["counts"])
            return result


def job_info(work: Path, job: str | None = None, *, verify_products: bool = False) -> dict:
    with closing(connect(work)) as db:
        if job is None:
            return {
                "jobs": [
                    {"id": identifier, "source": source}
                    for identifier, source in db.execute("SELECT id,source FROM job")
                ]
            }
        job = object_id(job)
        row = db.execute("SELECT definition FROM job WHERE id=?", (job,)).fetchone()
        if row is None:
            raise ValueError(f"unknown job {job}")
        definition = json.loads(row[0])
        records = [
            {"path": path, "state": state, "outcome": json.loads(outcome) if outcome else None}
            for path, state, outcome in db.execute(
                "SELECT path,state,outcome FROM task WHERE job=? ORDER BY path", (job,)
            )
        ]
        result = {
            "id": job,
            "counts": {
                state: sum(t["state"] == state for t in records)
                for state in sorted({t["state"] for t in records})
            },
            "frames": records,
        }
        if (plan := definition.get("calibration_plan")) is not None:
            result["calibration"] = plan
            result["report"] = str(work / "reports" / f"{job}.json")
        if verify_products:
            outcome_counts = {"VERIFIED": 0, "FAILED": 0}
            for record in records:
                if record["state"] not in {"PARTIAL", "COMPLETE"}:
                    continue
                try:
                    outcome = record["outcome"]
                    identifier = object_id(outcome["id"])
                    product = (work / "products" / identifier / "science.fits").resolve()
                    if not product.is_relative_to((work / "products").resolve()):
                        raise ValueError("product path resolves outside the work registry")
                    verified = validate_product(product)
                    if verified["state"] != record["state"]:
                        raise ValueError("product state differs from the job receipt")
                except (
                    OSError,
                    ValueError,
                    TypeError,
                    KeyError,
                    RuntimeError,
                    fits.VerifyError,
                ) as exc:
                    record["product_integrity"] = {"status": "FAILED", "reason": str(exc)}
                    outcome_counts["FAILED"] += 1
                else:
                    record["product_integrity"] = {"status": "VERIFIED"}
                    outcome_counts["VERIFIED"] += 1
            result["product_integrity"] = outcome_counts
        return result
