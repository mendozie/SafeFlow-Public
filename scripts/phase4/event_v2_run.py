"""Registered, single-worker execution of event-world v2 research stages."""

import argparse
import hashlib
import json
import math
import os
import platform
import sys
import time
from importlib.metadata import version
from pathlib import Path

import psutil

from scripts.phase4.issue9_supervisor import ResourceLimits, check_preflight, supervise_stage
from scripts.phase4.nr_package_run import validate_registration, validate_storage

ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def validate_output_location(output, config):
    output = Path(output).resolve()
    if output != Path(config["output"]).resolve():
        raise ValueError("registered_output_location_required")
    return output


def load_checkpoint(path, expected_sha256, registration_sha256):
    if digest(path) != expected_sha256:
        raise ValueError("checkpoint_anchor_mismatch")
    ledger = read_json(path)
    if not isinstance(ledger, list):
        raise ValueError("invalid_checkpoint_schema")
    stages = set()
    for row in ledger:
        if not isinstance(row, dict):
            raise ValueError("invalid_checkpoint_schema")
        elapsed = row.get("elapsed_seconds")
        stage = row.get("stage")
        if (
            not isinstance(stage, str)
            or stage in stages
            or row.get("status") not in ("succeeded", "failed", "incomplete", "running")
            or row.get("registration_sha256") != registration_sha256
            or type(elapsed) not in (int, float)
            or not math.isfinite(elapsed)
            or elapsed < 0
        ):
            raise ValueError("invalid_checkpoint_schema")
        stages.add(stage)
        if row["status"] != "running" and not row.get("evidence_files"):
            raise ValueError("checkpoint_resource_evidence_required")
    return ledger


def save_json(path, value):
    path = Path(path)
    pending = path.with_name(path.name + ".pending")
    with pending.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, path)


def capture_stage_outputs(target):
    """Snapshot every terminal payload after the supervised worker has stopped."""
    target = Path(target).resolve(strict=True)
    manifest_path = target / "manifest.json"
    files = {}
    for path in sorted(target.rglob("*")):
        if path.is_file() and path != manifest_path:
            if not path.resolve().is_relative_to(target):
                raise ValueError("stage_output_outside_directory")
            files[path.relative_to(target).as_posix()] = digest(path)
    save_json(manifest_path, {"files": files})
    return digest(manifest_path)


def verify_outputs(output, ledger):
    completed = {}
    for attempt in ledger:
        if attempt["status"] == "running":
            raise ValueError("unresolved_attempt_requires_checkpoint_review")
        for name, expected in attempt.get("evidence_files", {}).items():
            path = (output / name).resolve()
            if not path.is_relative_to(output) or digest(path) != expected:
                raise ValueError("resource_evidence_mismatch")
        completed[attempt["stage"]] = attempt["status"] == "succeeded"
        manifest_path = output / attempt["stage"] / "manifest.json"
        if digest(manifest_path) != attempt["manifest_sha256"]:
            raise ValueError("stage_manifest_mismatch")
        files = read_json(manifest_path)["files"]
        actual = {
            path.relative_to(manifest_path.parent).as_posix()
            for path in manifest_path.parent.rglob("*")
            if path.is_file() and path != manifest_path
        }
        if actual != set(files):
            raise ValueError("stage_payload_set_mismatch")
        for name, expected in files.items():
            path = (manifest_path.parent / name).resolve()
            if not path.is_relative_to(manifest_path.parent) or digest(path) != expected:
                raise ValueError("stage_output_mismatch")
    return completed


def authorize_stage(stage, protocol, ledger, completed):
    """Return whether dependencies and the immutable attempt budget allow launch."""
    dependencies = {
        "development": [],
        "controls": ["development"],
        "train-data": ["controls"],
        "tuning": [f"fit-{name}" for name in protocol["fit_schedule"]],
        "audit": ["tuning"],
        "report": ["audit"],
    }
    for name in protocol["fit_schedule"]:
        dependencies[f"fit-{name}"] = ["controls", "train-data"]
    if stage not in dependencies:
        raise ValueError("unknown_stage")
    if any(row["stage"] == stage for row in ledger):
        raise ValueError("already_attempted")
    if (
        stage.startswith("fit-")
        and sum(row["stage"].startswith("fit-") for row in ledger) >= protocol["maximum_fit_attempts"]
    ):
        raise ValueError("fit_budget_exhausted")
    if any(not completed.get(name, False) for name in dependencies[stage]):
        raise ValueError("dependencies_not_satisfied")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--registration-sha256", required=True)
    parser.add_argument("--checkpoint-sha256", required=True)
    args = parser.parse_args()
    output = args.output.resolve(strict=True)
    registration_path = output / "registration.json"
    if digest(registration_path) != args.registration_sha256:
        raise ValueError("registration_anchor_mismatch")
    registration = read_json(registration_path)
    actual_versions = {name: version(name) for name in registration["runtime_versions"] if name != "python"}
    actual_versions["python"] = platform.python_version()
    if actual_versions != registration["runtime_versions"]:
        raise ValueError("registered_runtime_versions_required")
    protocol_path = output / "protocol.json"
    validate_registration(ROOT, protocol_path, registration)
    protocol = read_json(protocol_path)
    if protocol["final_allowed"] or protocol["activation_allowed"] or protocol["maximum_fit_attempts"] != 6:
        raise ValueError("closed_final_six_fit_contract_required")
    config = read_json(output / "local-config.json")
    if digest(output / "local-config.json") != registration["local_config_sha256"]:
        raise ValueError("local_config_mismatch")
    validate_output_location(output, config)
    if Path(sys.executable).resolve() != Path(config["python"]).resolve():
        raise ValueError("registered_interpreter_required")
    if output.drive.upper() != "H:":
        raise ValueError("registered_H_storage_required")
    temporary = output / "tmp"
    for archive in config["historical_archives"]:
        validate_storage(archive, output, temporary)
    if sys.platform != "win32":
        raise ValueError("Windows_Job_required")
    import msvcrt

    with (output / "worker.lock").open("a+b") as lock:
        lock.seek(0, 2)
        if lock.tell() == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        ledger_path = output / "attempts.json"
        ledger = load_checkpoint(ledger_path, args.checkpoint_sha256, args.registration_sha256)
        completed = verify_outputs(output, ledger)
        authorize_stage(args.stage, protocol, ledger, completed)
        used = sum(row["elapsed_seconds"] for row in ledger)
        limits = ResourceLimits.from_protocol(protocol["resources"])
        check_preflight(output, limits)
        if used >= limits.total_wall_seconds:
            raise ValueError("total_compute_exhausted")
        stage_output = output / args.stage
        if stage_output.exists():
            raise ValueError("existing_stage_preserved_no_retry")
        temporary.mkdir(exist_ok=True)
        stage_output.mkdir()
        os.environ["TEMP"] = os.environ["TMP"] = str(temporary)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        attempt = {
            "stage": args.stage,
            "status": "running",
            "elapsed_seconds": 0.0,
            "registration_sha256": args.registration_sha256,
            "supervisor_pid": os.getpid(),
            "supervisor_create_time": psutil.Process().create_time(),
        }
        ledger.append(attempt)
        save_json(ledger_path, ledger)  # fit attempts are consumed before spawning
        command = [
            sys.executable,
            "-B",
            "-m",
            "scripts.phase4.event_v2_worker",
            "--output",
            str(output),
            "--stage",
            args.stage,
        ]
        report = supervise_stage(
            output,
            command,
            limits=limits,
            stage=args.stage,
            total_started=time.monotonic() - used,
            is_fit=args.stage.startswith("fit-"),
        )
        attempt.update(status=report["status"], elapsed_seconds=report["elapsed_seconds"], reason=report.get("reason"))
        evidence = [output / f"resources-{args.stage}.json"]
        if report["stdout_stderr_path"]:
            evidence.append(output / report["stdout_stderr_path"])
        attempt["evidence_files"] = {path.relative_to(output).as_posix(): digest(path) for path in evidence}
        try:
            attempt["manifest_sha256"] = capture_stage_outputs(stage_output)
            validate_registration(ROOT, protocol_path, registration)
            verify_outputs(output, ledger)
        except Exception as exc:
            attempt.update(status="failed", reason=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            save_json(ledger_path, ledger)
        print(
            json.dumps({"attempt": attempt, "checkpoint_sha256": digest(ledger_path)}, ensure_ascii=False), flush=True
        )
        return 0 if attempt["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
