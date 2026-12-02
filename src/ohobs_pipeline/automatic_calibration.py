"""Plan independent, screened calibration stacks and pin their master IDs."""

from collections import defaultdict
from pathlib import Path

from astropy.io import fits

from .calibration_screen import reference_noise, screen_flat, screen_raw
from .config import Config
from .ingest import (
    FitsError,
    Frame,
    discover,
    file_signature,
    frame_kind,
    inspect_frame,
    open_fits,
    require_calibration_metadata,
)
from .integrity import digest, identity
from .masters import (
    CalibrationError,
    Master,
    MasterPlan,
    bias_eligible,
    compatible,
    detector_key,
    load_master,
    optical_key,
    plan_master,
    reference_kind,
    verify_flat_lineage,
)
from .origin import Origin, OriginError, classify_origin, require_workflow

CALIBRATION_KINDS = {"DARK", "FLAT_DARK", "FLAT", "BIAS"}
INPUT_ERRORS = (OSError, ValueError, fits.VerifyError)
MASTER_ERRORS = (*INPUT_ERRORS, LookupError, TypeError, ArithmeticError, RuntimeError, MemoryError)


def _header(path: Path, config: Config, size: int) -> tuple[str | None, Origin | None]:
    if not (0 < size <= config.max_input_mib * 2**20 and size % 2880 == 0):
        return None, None
    with open_fits(path) as hdus:
        origin = classify_origin(*(h.header for h in hdus))
        return frame_kind(hdus, config), origin


def inventory(
    source: Path, config: Config
) -> tuple[list[tuple[str, str]], list[Frame], list[tuple[int, Frame]], dict[str, dict]]:
    """Inspect source lights and both calibration roots, retaining invalid inputs."""
    science = []
    lights = []
    calibrations = []
    entries: dict[str, dict] = {}
    origins: set[Origin] = set()
    seen = set()
    roots = [source]
    if config.calibration_dir is not None:
        roots.append(config.calibration_dir)
    for scope, directory in enumerate(roots):
        for path in discover(directory, exclude=config.work_dir.resolve()):
            if path in seen:
                continue
            seen.add(path)
            kind, origin, frame, checksum, signature = None, None, None, None, None
            try:
                signature = file_signature(path)
                kind, origin = _header(path, config, signature[2])
            except INPUT_ERRORS:
                # Full ingestion supplies the diagnostic for malformed source inputs.
                pass
            if scope and kind == "LIGHT":
                continue
            if not scope and origin is not None:
                origins.add(origin)
            try:
                frame = inspect_frame(path, config)
                checksum = frame.sha256
                kind = frame.values["kind"]
                require_calibration_metadata(frame, config)
                if frame.signature != signature:
                    raise FitsError("input changed during discovery")
            except INPUT_ERRORS as exc:
                entries[str(path)] = {
                    "kind": kind,
                    "sha256": checksum,
                    "status": "REJECTED",
                    "reasons": [str(exc)],
                }
                frame = None
            if not scope and kind not in CALIBRATION_KINDS:
                try:
                    checksum = checksum or digest(path)
                except OSError:
                    # A disappeared input cannot be scheduled, but remains in the report.
                    continue
                if frame is None:
                    entries[str(path)]["sha256"] = checksum
                science.append((str(path), checksum))
                if frame is not None:
                    lights.append(frame)
            elif frame is not None and kind in CALIBRATION_KINDS:
                calibrations.append((scope, frame))
    if len(origins) > 1:
        raise OriginError("batch contains mixed data origins or simulator identities")
    for origin in origins:
        require_workflow(origin, config.synthetic_test)
    return science, lights, calibrations, entries


def _thermal_stacks(frames: list[Frame], tolerance: float) -> list[list[Frame]]:
    """Find maximal temperature windows without assigning boundary frames arbitrarily."""
    bins = defaultdict(list)
    for frame in frames:
        bins[frame.values["temp"]].append(frame)
    temperatures = sorted(bins)
    end = 0
    stacks = []
    for start, temperature in enumerate(temperatures):
        next_end = end
        while next_end < len(temperatures) and temperatures[next_end] - temperature <= tolerance:
            next_end += 1
        if next_end > end:
            stacks.append([frame for t in temperatures[start:next_end] for frame in bins[t]])
            end = next_end
    return stacks


class CalibrationPlanner:
    def __init__(self, config: Config, entries: dict, dry_run: bool):
        self.config = config
        self.dry_run = dry_run
        self.entries = entries
        self.minimum = config.calibration.min_frames
        self.tolerance = config.calibration.temperature_tolerance_c + 1e-12
        self.groups: dict[tuple[int, str, str], list[Frame]] = defaultdict(list)
        self.registry: dict[str, Master] = {}
        self.registry_errors: dict[str, str] = {}
        self.rejected_samples: set[str] = set()
        self.screened_flats: dict[str, Frame] = {}
        self.materialized: dict[str, Master | None] = {}
        self.manifest_hashes: dict[str, str] = {}
        self.master_actions: dict[str, str] = {}
        self.master_details: dict[str, dict] = {}
        self.failed_masters: dict[str, str] = {}
        self.flat_screen: dict[tuple[str, str], tuple[dict, list[str]]] = {}
        self.screening_policy = identity(
            {
                "schema": 1,
                "screen": config.calibration_screen.model_dump(mode="json"),
                "detector": config.detector.model_dump(mode="json"),
                "peak_code_limit": config.calibration.flat_peak_code_fraction_max or 0.99,
            }
        )
        for path in sorted((config.work_dir / "masters").glob("*/")):
            if not path.name.startswith("."):
                try:
                    self.registry[path.name] = load_master(config, path.name)
                except MASTER_ERRORS as exc:
                    self.registry_errors[path.name] = str(exc)

    def _detector(self, frame: Frame) -> str:
        return identity((frame.origin, detector_key(frame, self.config)))

    def screen(self, calibrations: list[tuple[int, Frame]]) -> None:
        seen: dict[str, str] = {}
        for scope, frame in calibrations:
            path = str(frame.path)
            row = self.entries[path] = {"kind": frame.values["kind"], "sha256": frame.sha256}
            if frame.sha256 in seen:
                row.update(status="REJECTED", reasons=[f"duplicate of {seen[frame.sha256]}"])
                continue
            seen[frame.sha256] = path
            try:
                metrics, reasons = screen_raw(frame, self.config)
            except MASTER_ERRORS as exc:
                metrics, reasons = {}, [str(exc)]
            row.update(
                status="REJECTED" if reasons else "SCREENED",
                reasons=reasons,
                measurements=metrics,
            )
            if not reasons:
                self.groups[scope, frame.values["kind"], self._detector(frame)].append(frame)
                if frame.values["kind"] == "FLAT":
                    self.screened_flats[frame.sha256] = frame
            else:
                self.rejected_samples.add(frame.sha256)

    def _record_master(self, identifier: str, definition: dict, source: str, policy: str | None):
        self.master_details[identifier] = {
            "kind": definition["kind"],
            "exposure": definition["exposure"],
            "temperature_range": definition["temperature_range"],
            "input_sha256": definition["inputs"],
            "flat_dark": definition["flat_dark"],
            "source": source,
            "screening_policy": policy,
        }

    def _verify(self, master: Master) -> None:
        if master.id in self.manifest_hashes:
            return
        if master.id in self.failed_masters:
            raise CalibrationError(self.failed_masters[master.id])
        try:
            stats = master.manifest["statistics"]
            if stats["valid_pixels"] / stats["pixels"] < (
                self.config.calibration_screen.min_usable_fraction
            ):
                raise CalibrationError(
                    "master usable pixel fraction is below the configured minimum"
                )
            shape = tuple(master.manifest["definition"]["detector"]["shape"])
            with master.images() as images:
                if any(images[key].hdu.shape != shape for key in ("DATA", "VAR", "TEMPVAR", "DQ")):
                    raise CalibrationError("master image planes have incompatible dimensions")
            self.manifest_hashes[master.id] = digest(master.directory / "manifest.json")
        except MASTER_ERRORS as exc:
            self.failed_masters[master.id] = str(exc)
            raise

    def _build(self, plan: MasterPlan) -> Master | None:
        if plan.id in self.failed_masters:
            raise CalibrationError(self.failed_masters[plan.id])
        if plan.id not in self.materialized:
            existing = self.registry.get(plan.id)
            try:
                master = existing
                if master is None and not self.dry_run:
                    master = plan.build(
                        self.config,
                        min_usable_fraction=self.config.calibration_screen.min_usable_fraction,
                        screening=self.screening_policy,
                    )
                if master is not None:
                    self._verify(master)
            except MASTER_ERRORS as exc:
                self.failed_masters[plan.id] = str(exc)
                raise
            self.materialized[plan.id] = master
            self.master_actions[plan.id] = (
                "REUSED" if existing else "PLANNED" if self.dry_run else "BUILT"
            )
            self._record_master(plan.id, plan.definition, "SCREENED_RAW", self.screening_policy)
        return self.materialized[plan.id]

    def _check_screening_record(self, master: Master) -> None:
        # Older masters can have valid provenance without a record of this screening.
        policy = master.manifest.get("screening_policy")
        if self.config.calibration_screen.require_detector_limits and (
            policy != self.screening_policy
            or master.manifest["definition"].get("screening_policy") != policy
        ):
            raise CalibrationError("strict detector screening requires a matching screening record")
        self._verify(master)

    def _record_reuse(self, master: Master) -> None:
        self.master_actions.setdefault(master.id, "REUSED")
        if master.id not in self.master_details:
            self._record_master(
                master.id,
                master.manifest["definition"],
                "REGISTRY",
                master.manifest.get("screening_policy"),
            )

    def _plan_master(
        self, frames: list[Frame], role: str, offset_id: str | None = None
    ) -> MasterPlan:
        return plan_master(
            frames,
            self.config,
            kind=role,
            flat_dark_id=offset_id,
            screening_policy=(
                self.screening_policy
                if self.config.calibration_screen.require_detector_limits
                else None
            ),
        )

    def _registry_reference(
        self, targets: list[Frame], role: str, excluded: set[str], explicit: str | None
    ) -> tuple[str, Master, set[str]]:
        matches = []
        problems = []
        if explicit is not None:
            if explicit not in self.registry:
                raise CalibrationError(
                    f"{role} master {explicit} unavailable: {self.registry_errors.get(explicit, 'missing')}"
                )
            available = [self.registry[explicit]]
        else:
            available = list(self.registry.values())
        for master in available:
            try:
                if not all(compatible(master, target, self.config, role) for target in targets):
                    continue
                samples = master.manifest["definition"]["inputs"]
                used = set(samples)
                dependency = None
                if role == "FLAT":
                    dependency = verify_flat_lineage(master, self.config)
                    used.update(dependency.manifest["definition"]["inputs"])
                if self.rejected_samples.intersection(used):
                    problems.append(f"{master.id}: contains a sample rejected by current screening")
                    continue
                if excluded.intersection(used):
                    problems.append(f"{master.id}: calibration samples overlap")
                    continue
                self._check_screening_record(master)
                if dependency is not None:
                    self._check_screening_record(dependency)
                    present = [
                        self.screened_flats[sample]
                        for sample in samples
                        if sample in self.screened_flats
                    ]
                    if len(self._screen_flats(present, dependency)) != len(present):
                        problems.append(
                            f"{master.id}: contains a flat rejected by current screening"
                        )
                        continue
                matches.append((master, dependency, used))
            except MASTER_ERRORS as exc:
                problems.append(f"{master.id}: {exc}")
        if len(matches) == 1:
            master, dependency, used = matches[0]
            self._record_reuse(master)
            if dependency is not None:
                self._record_reuse(dependency)
            return master.id, master, used
        detail = ", ".join(m[0].id for m in matches) if matches else "; ".join(problems)
        raise CalibrationError(f"expected one compatible {role}, found {len(matches)} ({detail})")

    def offset(
        self, targets: list[Frame], role: str, excluded: set[str], explicit: str | None = None
    ) -> tuple[str, Master | None, set[str]]:
        if explicit is not None:
            return self._registry_reference(targets, role, excluded, explicit)
        problems = []
        detector = self._detector(targets[0])
        raw_roles = ("FLAT_DARK", "DARK") if role == "FLAT_DARK" else (role,)
        for raw_role in raw_roles:
            for scope in (0, 1):
                frames = [
                    frame
                    for frame in self.groups[scope, raw_role, detector]
                    if frame.sha256 not in excluded
                    and all(
                        abs(frame.values["temp"] - target.values["temp"]) <= self.tolerance
                        and (
                            frame.values["exposure"] == 0
                            and bias_eligible(target.values["exposure"], self.config)
                            if role == "BIAS"
                            else frame.values["exposure"] == target.values["exposure"]
                        )
                        for target in targets
                    )
                ]
                stacks = [
                    stack
                    for stack in _thermal_stacks(frames, self.tolerance)
                    if len(stack) >= self.minimum
                ]
                if len(stacks) > 1:
                    raise CalibrationError(f"ambiguous {role} temperature stacks")
                if stacks:
                    try:
                        plan = self._plan_master(stacks[0], role)
                        return plan.id, self._build(plan), set(plan.definition["inputs"])
                    except MASTER_ERRORS as exc:
                        problems.append(str(exc))
                elif frames:
                    problems.append(
                        f"{role} has {len(frames)} matching raw frames across temperature windows; "
                        f"needs {self.minimum} compatible frames"
                    )
        try:
            return self._registry_reference(targets, role, excluded, None)
        except CalibrationError as exc:
            if problems:
                raise CalibrationError("; ".join([*problems, str(exc)])) from exc
            raise

    def _screen_flats(self, frames: list[Frame], reference: Master) -> list[Frame]:
        pending = [
            frame for frame in frames if (frame.sha256, reference.id) not in self.flat_screen
        ]
        if pending:
            with reference.images() as images:
                noise = reference_noise(images, pending[0].shape, self.config)
                for frame in pending:
                    try:
                        result = screen_flat(frame, self.config, images, noise)
                    except MASTER_ERRORS as exc:
                        result = {}, [str(exc)]
                    self.flat_screen[frame.sha256, reference.id] = result
                    row = self.entries[str(frame.path)]
                    row.setdefault("flat_checks", {})[reference.id] = {
                        "measurements": result[0],
                        "reasons": result[1],
                    }
        return [frame for frame in frames if not self.flat_screen[frame.sha256, reference.id][1]]

    def flat(
        self, light: Frame, excluded: set[str], explicit: str | None
    ) -> tuple[str | None, str]:
        if explicit is not None:
            identifier, master, _ = self._registry_reference([light], "FLAT", excluded, explicit)
            return identifier, master.manifest["definition"]["flat_dark"]
        problems = []
        detector = self._detector(light)
        optics = optical_key(light, self.config)
        offset_role = "BIAS" if reference_kind(self.config) == "BIAS" else "FLAT_DARK"
        for scope in (0, 1):
            exposures = defaultdict(list)
            for frame in self.groups[scope, "FLAT", detector]:
                if optical_key(frame, self.config) == optics:
                    exposures[frame.values["exposure"]].append(frame)
            candidates: list[tuple[MasterPlan, str]] = []
            pending: list[str] = []
            for group in exposures.values():
                for frames in _thermal_stacks(group, self.tolerance):
                    if len(frames) < self.minimum:
                        problems.append(
                            f"FLAT has {len(frames)} raw-screened frames; needs {self.minimum}"
                        )
                        continue
                    try:
                        forbidden = excluded | {f.sha256 for f in frames}
                        offset_id, reference, _ = self.offset(frames, offset_role, forbidden)
                        if reference is None:
                            pending.append(offset_id)
                            continue
                        valid = self._screen_flats(frames, reference)
                        if len(valid) < self.minimum:
                            problems.append(
                                f"FLAT has {len(valid)} valid frames; needs {self.minimum}"
                            )
                            continue
                        plan = self._plan_master(valid, "FLAT", offset_id)
                        candidates.append((plan, offset_id))
                    except MASTER_ERRORS as exc:
                        problems.append(str(exc))
            selected = []
            for plan, offset_id in candidates:
                try:
                    self._build(plan)
                    selected.append((plan.id, offset_id))
                except MASTER_ERRORS as exc:
                    problems.append(str(exc))
            if len(selected) + len(pending) > 1:
                raise CalibrationError("ambiguous compatible raw FLAT stacks")
            if selected:
                return selected[0]
            if pending:
                return None, pending[0]
        try:
            identifier, master, _ = self._registry_reference([light], "FLAT", excluded, None)
            return identifier, master.manifest["definition"]["flat_dark"]
        except CalibrationError as exc:
            if problems:
                raise CalibrationError("; ".join([*problems, str(exc)])) from exc
            raise

    def plan(self, lights: list[Frame], dark: str | None, flat: str | None) -> dict:
        choices: dict[str, dict] = {}
        for light in lights:
            path = str(light.path)
            excluded = {light.sha256}
            choice: dict = {}
            choices[path] = choice
            samples: set[str] = set()
            errors = []
            try:
                identifier, _, samples = self.offset(
                    [light], reference_kind(self.config), excluded, dark
                )
                choice["dark"] = identifier
            except MASTER_ERRORS as exc:
                errors.append(str(exc))
            try:
                flat_id, offset_id = self.flat(light, excluded | samples, flat)
                choice.update(
                    flat=flat_id,
                    flat_dark=offset_id,
                    status="READY" if flat_id is not None else "PLANNED",
                )
            except MASTER_ERRORS as exc:
                errors.append(str(exc))
            if errors:
                choice.update(status="FAILED", reason="; ".join(errors))
        master_inputs = defaultdict(list)
        for identifier, details in self.master_details.items():
            if details["source"] == "SCREENED_RAW":
                for sample in details["input_sha256"]:
                    master_inputs[sample].append(identifier)
        for row in self.entries.values():
            checks = row.get("flat_checks", {}).values()
            if checks and all(check["reasons"] for check in checks):
                row.update(
                    status="REJECTED",
                    reasons=sorted({reason for check in checks for reason in check["reasons"]}),
                )
            if row["status"] == "SCREENED" and row["sha256"] in master_inputs:
                row.update(status="USED", masters=sorted(master_inputs[row["sha256"]]))
        return {
            "frames": self.entries,
            "exposures": choices,
            "master_actions": self.master_actions,
            "masters": self.master_details,
            "master_manifests": self.manifest_hashes,
            "master_errors": {**self.registry_errors, **self.failed_masters},
            "screening": self.config.calibration_screen.model_dump(mode="json"),
            "flat_peak_code_fraction_max": self.config.calibration.flat_peak_code_fraction_max
            or 0.99,
            "quality_limits": self.config.quality.for_batch().model_dump(mode="json"),
        }
