"""Pinned zero-fit receiver source study, one attempted stage per output."""

import argparse
import importlib.metadata
import math
import os
import platform
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import psutil

from scripts.phase4.event_v2_run import (
    capture_stage_outputs,
    digest,
    load_checkpoint,
    read_json,
    save_json,
    validate_output_location,
    verify_outputs,
)
from scripts.phase4.issue9_supervisor import ResourceLimits, check_preflight, supervise_stage
from scripts.phase4.nr_package_run import validate_registration, validate_storage

ROOT = Path(__file__).resolve().parents[2]

STAGES = ("development", "sources", "controls", "frontier", "report")
DEPENDENCIES = {name: list(STAGES[index - 1 : index]) for index, name in enumerate(STAGES)}


def validate_protocol(protocol):
    """Return fixed resource limits for the registered zero-fit contract."""
    if (
        type(protocol.get("fit_budget")) is not int
        or protocol["fit_budget"] != 0
        or protocol.get("final_allowed") is not False
        or protocol.get("activation_allowed") is not False
    ):
        raise ValueError("zero_fit_closed_final_activation_required")
    if protocol.get("version") != "receiver-source-study.v1":
        raise ValueError("registered_protocol_version_required")
    if protocol.get("stages") != list(STAGES) or protocol.get("stage_dependencies") != DEPENDENCIES:
        raise ValueError("fixed_stages_dependencies_required")
    _finite_tree(protocol)
    resources = protocol["resources"]
    fixed = {
        "logical_cpu_affinity": 4,
        "numerical_library_threads": 1,
        "sampled_total_rss_bytes": 5 * 1024**3,
        "windows_job_commit_bytes": 6 * 1024**3,
        "minimum_free_ram_before_start_bytes": 2 * 1024**3,
        "minimum_free_disk_before_start_bytes": 20 * 1024**3,
        "maximum_new_output_bytes": 512 * 1024**2,
        "total_wall_seconds": 1800,
        "max_simultaneous_fit_workers": 1,
    }
    if set(resources) != set(ResourceLimits.__dataclass_fields__):
        raise ValueError("fixed_resource_schema_required")
    if any(type(resources[name]) is not int or resources[name] != expected for name, expected in fixed.items()):
        raise ValueError("fixed_resource_limits_required")
    for name, expected in (("sampling_interval_seconds", 0.25), ("per_fit_wall_seconds", 1800)):
        if type(resources[name]) not in (int, float) or resources[name] != expected:
            raise ValueError("fixed_resource_limits_required")
    return ResourceLimits.from_protocol(protocol["resources"])


def _finite_tree(value):
    if type(value) is float and not math.isfinite(value):
        raise ValueError("nonfinite_registered_value")
    if isinstance(value, dict):
        for child in value.values():
            _finite_tree(child)
    elif isinstance(value, list):
        for child in value:
            _finite_tree(child)


def authorize_stage(stage, protocol, ledger, completed):
    limits = validate_protocol(protocol)
    if stage not in STAGES:
        raise ValueError("unknown_stage")
    if any(row["stage"] == stage for row in ledger):
        raise ValueError("already_attempted")
    if any(not completed.get(name, False) for name in DEPENDENCIES[stage]):
        raise ValueError("dependencies_not_satisfied")
    elapsed = [row["elapsed_seconds"] for row in ledger]
    if any(type(value) not in (int, float) or not math.isfinite(value) or value < 0 for value in elapsed):
        raise ValueError("invalid_checkpoint_schema")
    if sum(elapsed) >= limits.total_wall_seconds:
        raise ValueError("total_compute_exhausted")
    if [row["stage"] for row in ledger] != list(STAGES[: len(ledger)]):
        raise ValueError("invalid_stage_history")
    return True


def execute_stage(output, stage, registration_sha256, checkpoint_sha256, *, root=ROOT):
    output = Path(output).resolve(strict=True)
    protocol, _, limits = validate_registered_run(output, registration_sha256, root=root)
    with worker_lock(output):
        ledger_path = output / "attempts.json"
        ledger = load_checkpoint(ledger_path, checkpoint_sha256, registration_sha256)
        completed = verify_outputs(output, ledger)
        authorize_stage(stage, protocol, ledger, completed)
        check_preflight(output, limits)
        target = output / stage
        if target.exists():
            raise ValueError("existing_stage_preserved_no_retry")
        target.mkdir()
        temporary = output / "tmp"
        temporary.mkdir(exist_ok=True)
        used = sum(row["elapsed_seconds"] for row in ledger)
        attempt = {
            "stage": stage,
            "status": "running",
            "elapsed_seconds": 0.0,
            "registration_sha256": registration_sha256,
            "supervisor_pid": os.getpid(),
            "supervisor_create_time": psutil.Process().create_time(),
        }
        ledger.append(attempt)
        save_json(ledger_path, ledger)  # Consume before launching, including a failed launch.
        started = time.monotonic()
        report_elapsed = 0.0
        previous = {name: os.environ.get(name) for name in ("TEMP", "TMP", "PYTHONDONTWRITEBYTECODE")}
        terminal = output / f"runner-terminal-{stage}.json"
        try:
            os.environ.update(TEMP=str(temporary), TMP=str(temporary), PYTHONDONTWRITEBYTECODE="1")
            command = [
                sys.executable,
                "-B",
                "-m",
                "scripts.phase4.receiver_study_worker",
                "--output",
                str(output),
                "--stage",
                stage,
                "--registration-sha256",
                registration_sha256,
                "--checkpoint-sha256",
                digest(ledger_path),
            ]
            report = supervise_stage(
                output, command, limits=limits, stage=stage, total_started=started - used, is_fit=False
            )
            _finite_tree(report)
            report_elapsed = report["elapsed_seconds"]
            if type(report_elapsed) not in (int, float) or report_elapsed < 0:
                raise ValueError("invalid_supervisor_elapsed")
            if report["status"] not in ("succeeded", "failed", "incomplete"):
                raise ValueError("invalid_supervisor_status")
            attempt.update(status=report["status"], reason=report.get("reason"))
            validate_registered_run(output, registration_sha256, root=root)
            check_preflight(output, limits)
        except BaseException as exc:
            report_elapsed = (
                report_elapsed
                if type(report_elapsed) in (int, float) and math.isfinite(report_elapsed) and report_elapsed >= 0
                else 0.0
            )
            attempt.update(status="failed", reason=f"{type(exc).__name__}: {exc}")
        finally:
            for name, value in previous.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            attempt["elapsed_seconds"] = max(time.monotonic() - started, report_elapsed)
            if used + attempt["elapsed_seconds"] > limits.total_wall_seconds:
                attempt.update(status="failed", reason="total_compute_exhausted")
            save_json(
                terminal,
                {
                    "stage": stage,
                    "status": attempt["status"],
                    "reason": attempt.get("reason"),
                    "elapsed_seconds": attempt["elapsed_seconds"],
                },
            )
            evidence = [terminal]
            for name in (f"resources-{stage}.json", f"worker-{stage}.log"):
                path = output / name
                if path.is_file() and path.resolve().is_relative_to(output):
                    evidence.append(path)
            attempt["evidence_files"] = {path.relative_to(output).as_posix(): digest(path) for path in evidence}
            try:
                attempt["manifest_sha256"] = capture_stage_outputs(target)
                verify_outputs(output, ledger)
            except Exception as exc:
                attempt.update(status="failed", reason=f"{type(exc).__name__}: {exc}")
                # Preserve unsafe payloads. A missing/invalid manifest blocks every subsequent stage.
            finally:
                attempt["elapsed_seconds"] = max(time.monotonic() - started, report_elapsed)
                if used + attempt["elapsed_seconds"] > limits.total_wall_seconds:
                    attempt.update(status="failed", reason="total_compute_exhausted")
                save_json(
                    terminal,
                    {
                        "stage": stage,
                        "status": attempt["status"],
                        "reason": attempt.get("reason"),
                        "elapsed_seconds": attempt["elapsed_seconds"],
                    },
                )
                attempt["evidence_files"][terminal.name] = digest(terminal)
                save_json(ledger_path, ledger)
        return 0 if attempt["status"] == "succeeded" else 1


def validate_registered_run(output, registration_sha256, *, root=ROOT):
    """Validate immutable anchors and the exact local execution environment."""
    output = Path(output).resolve(strict=True)
    if digest(output / "registration.json") != registration_sha256:
        raise ValueError("registration_anchor_mismatch")
    registration = read_json(output / "registration.json")
    _finite_tree(registration)
    expected = registration["runtime_versions"]
    if not isinstance(expected, dict) or "python" not in expected:
        raise ValueError("registered_runtime_versions_required")
    actual = {name: importlib.metadata.version(name) for name in expected if name != "python"}
    actual["python"] = platform.python_version()
    if actual != expected:
        raise ValueError("registered_runtime_versions_required")
    validate_registration(root, output / "protocol.json", registration)
    protocol = read_json(output / "protocol.json")
    limits = validate_protocol(protocol)
    config_path = output / "local-config.json"
    if digest(config_path) != registration["local_config_sha256"]:
        raise ValueError("local_config_mismatch")
    config = read_json(config_path)
    _finite_tree(config)
    validate_output_location(output, config)
    if Path(sys.executable).resolve() != Path(config["python"]).resolve():
        raise ValueError("registered_interpreter_required")
    if sys.platform != "win32":
        raise ValueError("Windows_Job_required")
    if output.drive.upper() != "H:":
        raise ValueError("registered_H_storage_required")
    temporary = output / "tmp"
    if Path(config["temporary"]).resolve() != temporary.resolve():
        raise ValueError("registered_temporary_location_required")
    archives = config["historical_archives"]
    if not isinstance(archives, list) or not archives:
        raise ValueError("historical_archive_boundaries_required")
    for archive in archives:
        validate_storage(archive, output, temporary)
    return protocol, config, limits


@contextmanager
def worker_lock(output):
    import msvcrt

    with (output / "worker.lock").open("a+b") as lock:
        lock.seek(0, 2)
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--registration-sha256", required=True)
    parser.add_argument("--checkpoint-sha256", required=True)
    return vars(parser.parse_args())


if __name__ == "__main__":
    raise SystemExit(execute_stage(**arguments()))
