"""Adopt completed zero-fit payloads without running scientific code."""

import copy
import hashlib
import json
import math
import shutil
import stat
from pathlib import Path, PurePosixPath

from scripts.phase4.event_v2_run import digest, load_checkpoint, save_json, verify_outputs
from scripts.phase4.receiver_study_run import validate_protocol

STAGES = ("development", "sources")
ALGORITHMS = (
    "scripts/phase4/receiver_study_world.py",
    "scripts/phase4/receiver_observation_v1.py",
    "scripts/phase4/receiver_study_diagnostics.py",
    "scripts/phase4/receiver_study_report.py",
)
RESOURCE_SOURCE_CHANGES = frozenset(
    (
        ".gitattributes",
        "scripts/phase4/receiver_study_run.py",
        "scripts/phase4/test_receiver_study_run.py",
        "docs/phase4/NR05_SOURCE_STUDY_PROTOCOL.md",
        "docs/phase4/NR05_SOURCE_STUDY_PROTOCOL.json",
    )
)
NEW_PREPARATION_SOURCES = frozenset(
    (
        "scripts/phase4/receiver_study_adopt.py",
        "scripts/phase4/test_receiver_study_adopt.py",
        "scripts/phase4/receiver_study_figures.py",
        "docs/phase4/NR05_SOURCE_STUDY_RAM_R2.md",
    )
)


def _canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _public_tree(value):
    if type(value) is dict:
        for key, child in value.items():
            if type(key) is not str:
                raise ValueError("native_json_values_required")
            _public_tree(child)
    elif type(value) is list:
        for child in value:
            _public_tree(child)
    elif type(value) not in (str, int, float, bool, type(None)):
        raise ValueError("native_json_values_required")
    elif type(value) is float and not math.isfinite(value):
        raise ValueError("nonfinite_value")


def _json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate_json_key")
            result[key] = value
        return result

    value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    _public_tree(value)
    return value


def _sha(value):
    if type(value) is not str or len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError("invalid_sha256")
    return value


def _name(value):
    if (
        type(value) is not str
        or not value
        or "\\" in value
        or ":" in value
        or value != PurePosixPath(value).as_posix()
        or PurePosixPath(value).is_absolute()
        or ".." in PurePosixPath(value).parts
        or value == "."
    ):
        raise ValueError("unsafe_relative_path")
    return value


def _no_links(path, *, tree=False):
    candidates = [path, *path.parents]
    if tree:
        candidates.extend(path.rglob("*"))
    for candidate in candidates:
        if candidate.is_symlink() or candidate.is_junction():
            raise ValueError("linked_path_not_adoptable")
        if candidate.exists():
            attributes = getattr(candidate.lstat(), "st_file_attributes", 0)
            if attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("linked_path_not_adoptable")


def _overlap(first, second):
    return first.is_relative_to(second) or second.is_relative_to(first)


def _producer(old, registration, ledger, new):
    if [row["stage"] for row in ledger] != list(STAGES) or any(row["status"] != "succeeded" for row in ledger):
        raise ValueError("exact_two_succeeded_stages_required")
    for path in old.iterdir():
        if any(
            path.name == stage
            or path.name.startswith((f"resources-{stage}", f"runner-terminal-{stage}", f"worker-{stage}"))
            for stage in ("controls", "frontier", "report")
        ):
            raise ValueError("downstream_artifact_not_adoptable")
    if digest(old / "protocol.json") != registration["protocol_sha256"]:
        raise ValueError("protocol_anchor_mismatch")
    if digest(old / "local-config.json") != registration["local_config_sha256"]:
        raise ValueError("config_anchor_mismatch")
    config = _json(old / "local-config.json")
    if Path(config["output"]).resolve() != old or Path(registration["output_location"]).resolve() != old:
        raise ValueError("producer_output_location_mismatch")
    temporary = Path(config["temporary"]).resolve()
    if temporary == old or not temporary.is_relative_to(old):
        raise ValueError("producer_temporary_outside_output")
    for archive in config["historical_archives"]:
        if _overlap(Path(archive).resolve(), new):
            raise ValueError("historical_output_overlap")
    snapshot = registration["source_snapshot"]
    sources = registration["sources"]
    if snapshot["directory"] != "source-snapshot" or not sources or type(snapshot["files"]) is not int:
        raise ValueError("source_snapshot_schema_mismatch")
    root = old / "source-snapshot"
    actual = {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}
    if actual != set(sources) or set(snapshot["sizes"]) != actual or snapshot["files"] != len(actual):
        raise ValueError("source_snapshot_file_set_mismatch")
    for name, expected in sources.items():
        path = root / _name(name)
        if (
            digest(path) != _sha(expected)
            or type(snapshot["sizes"][name]) is not int
            or path.stat().st_size != snapshot["sizes"][name]
        ):
            raise ValueError("source_snapshot_raw_bytes_mismatch")
    for row in ledger:
        manifest = _json(old / row["stage"] / "manifest.json")
        for name, expected in manifest["files"].items():
            _name(name)
            _sha(expected)
        for name, expected in row["evidence_files"].items():
            _name(name)
            _sha(expected)
            if name not in (
                f"resources-{row['stage']}.json",
                f"runner-terminal-{row['stage']}.json",
                f"worker-{row['stage']}.log",
            ):
                raise ValueError("unexpected_stage_evidence")
        resource_name = f"resources-{row['stage']}.json"
        terminal_name = f"runner-terminal-{row['stage']}.json"
        if resource_name not in row["evidence_files"] or terminal_name not in row["evidence_files"]:
            raise ValueError("resource_report_evidence_required")
        report = _json(old / resource_name)
        terminal = _json(old / terminal_name)
        elapsed, rss = report.get("elapsed_seconds"), report.get("peak_rss_bytes")
        if (
            report.get("stage") != row["stage"]
            or report.get("status") != "succeeded"
            or terminal.get("stage") != row["stage"]
            or terminal.get("status") != "succeeded"
            or type(elapsed) not in (int, float)
            or not 0 <= elapsed <= row["elapsed_seconds"]
            or type(rss) is not int
            or not 0 <= rss <= 5 * 1024**3
            or type(report.get("returncode")) is not int
            or report["returncode"] != 0
            or report.get("job_commit_limit_bytes") != 6 * 1024**3
            or type(report.get("job_commit_limit_bytes")) is not int
            or report.get("cpu_affinity") != [0, 1, 2, 3]
            or any(type(value) is not int for value in report["cpu_affinity"])
            or report.get("numerical_threads") != 1
            or type(report.get("numerical_threads")) is not int
            or report.get("sampling_interval_seconds") != 0.25
            or report.get("limit_exceeded") is not None
            or report.get("monitor_error") is not None
            or report.get("descendants_after_cleanup") is not False
            or report.get("descendants_after_worker_exit") is not False
        ):
            raise ValueError("resource_report_not_clean_within_caps")


def _compatible(old, registration, protocol, runtime, sources):
    for value in (protocol, runtime, sources):
        _public_tree(value)
        if type(value) is not dict:
            raise ValueError("native_json_mapping_required")
    previous = _json(old / "protocol.json")
    expected = copy.deepcopy(previous)
    if (
        type(previous["resources"]["minimum_free_ram_before_start_bytes"]) is not int
        or previous["resources"]["minimum_free_ram_before_start_bytes"] != 6 * 1024**3
    ):
        raise ValueError("unsupported_original_ram_reserve")
    expected["resources"]["minimum_free_ram_before_start_bytes"] = 2 * 1024**3
    if _canonical(expected) != _canonical(protocol):
        raise ValueError("protocol_delta_not_only_six_to_two_gib")
    validate_protocol(protocol)
    if _canonical(runtime) != _canonical(registration["runtime_versions"]):
        raise ValueError("runtime_mismatch")
    for name in ALGORITHMS:
        if name not in sources or name not in registration["sources"] or sources[name] != registration["sources"][name]:
            raise ValueError("algorithm_source_mismatch")
    if not set(registration["sources"]).issubset(sources):
        raise ValueError("registered_source_missing")
    for name, previous_hash in registration["sources"].items():
        if name not in RESOURCE_SOURCE_CHANGES and sources[name] != previous_hash:
            raise ValueError("registered_source_change_outside_resource_amendment")
    if set(sources) - set(registration["sources"]) - NEW_PREPARATION_SOURCES:
        raise ValueError("unexpected_new_source")
    for name, expected_hash in sources.items():
        _name(name)
        _sha(expected_hash)


def _closure(old, registration_sha, checkpoint_sha, elapsed):
    path = old / "CATALOG_CLOSURE.json"
    if not path.is_file():
        raise ValueError("closed_producer_required")
    closure = _json(path)
    if (
        closure.get("state") != "source_stages_complete_controls_not_started"
        or type(closure.get("fit_attempts")) is not int
        or closure["fit_attempts"] != 0
        or type(closure.get("scientific_attempts")) is not int
        or closure["scientific_attempts"] != 2
        or type(closure.get("scientific_elapsed_seconds")) not in (int, float)
        or closure["scientific_elapsed_seconds"] != elapsed
        or closure.get("registration_sha256") != registration_sha
        or closure.get("checkpoint_sha256") != checkpoint_sha
    ):
        raise ValueError("closure_producer_anchor_or_status_mismatch")
    files = closure.get("files")
    actual = {p.relative_to(old).as_posix() for p in old.rglob("*") if p.is_file() and p != path}
    if type(files) is not dict or set(files) != actual:
        raise ValueError("closure_file_set_mismatch")
    total = 0
    for name, receipt in files.items():
        target = old / _name(name)
        if (
            type(receipt) is not dict
            or type(receipt.get("bytes")) is not int
            or receipt["bytes"] < 0
            or target.stat().st_size != receipt["bytes"]
            or digest(target) != _sha(receipt.get("sha256"))
        ):
            raise ValueError("closure_raw_file_mismatch")
        total += receipt["bytes"]
    if type(closure.get("total_bytes")) is not int or closure["total_bytes"] != total:
        raise ValueError("closure_total_bytes_mismatch")
    return digest(path)


def prepare_adoption(
    old_output, old_registration_sha, old_checkpoint_sha, new_output, new_protocol, new_runtime_versions, new_sources
):
    """Return metadata/template; root registration and attempts are left to the R2 registrar.

    A failed copy preserves its partial new directory for inspection, never retries or
    overwrites it. The producer must already be stopped and closed by its owner.
    """
    old = Path(old_output).absolute()
    new = Path(new_output).absolute()
    _no_links(old, tree=True)
    _no_links(new)
    old = old.resolve(strict=True)
    new = new.resolve()
    if _overlap(old, new):
        raise ValueError("producer_destination_overlap")
    if new.exists():
        raise ValueError("fresh_output_required")
    _sha(old_registration_sha)
    _sha(old_checkpoint_sha)
    if digest(old / "registration.json") != old_registration_sha:
        raise ValueError("registration_anchor_mismatch")
    _json(old / "attempts.json")
    ledger = load_checkpoint(old / "attempts.json", old_checkpoint_sha, old_registration_sha)
    registration = _json(old / "registration.json")
    _producer(old, registration, ledger, new)
    verify_outputs(old, ledger)
    _compatible(old, registration, new_protocol, new_runtime_versions, new_sources)
    elapsed = sum(row["elapsed_seconds"] for row in ledger)
    if elapsed >= new_protocol["resources"]["total_wall_seconds"]:
        raise ValueError("total_compute_exhausted")
    closure_sha = _closure(old, old_registration_sha, old_checkpoint_sha, elapsed)
    plan = {}
    producer_anchors = {
        "registration.json": old_registration_sha,
        "attempts.json": old_checkpoint_sha,
        "protocol.json": registration["protocol_sha256"],
        "local-config.json": registration["local_config_sha256"],
    }
    producer_anchors["CATALOG_CLOSURE.json"] = closure_sha
    for name, expected in producer_anchors.items():
        plan[f"producer-r1/{name}"] = (old / name, expected)
    for name, expected in registration["sources"].items():
        plan[f"producer-r1/source-snapshot/{name}"] = (old / "source-snapshot" / name, expected)
    for row in ledger:
        target = old / row["stage"]
        manifest = _json(target / "manifest.json")
        plan[f"{row['stage']}/manifest.json"] = (target / "manifest.json", row["manifest_sha256"])
        for name, expected in manifest["files"].items():
            plan[f"{row['stage']}/{name}"] = (target / name, expected)
        for name in row["evidence_files"]:
            plan[name] = (old / name, row["evidence_files"][name])
    producer_evidence = {name: expected for name, (_, expected) in plan.items() if name.startswith("producer-r1/")}
    template = []
    for row in ledger:
        adopted = copy.deepcopy(row)
        adopted.update(
            original_attempt=copy.deepcopy(row),
            producer_sha256=old_registration_sha,
            producer_checkpoint_sha256=old_checkpoint_sha,
        )
        adopted["evidence_files"].update(producer_evidence)
        template.append(adopted)
    serialized_template = (json.dumps(template, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    metadata = {
        "version": "receiver-source-adoption.v1",
        "producer_sha256": old_registration_sha,
        "producer_checkpoint_sha256": old_checkpoint_sha,
        "producer_closure_sha256": closure_sha,
        "producer_source_commit": registration.get("source_commit"),
        "stages": list(STAGES),
        "elapsed_seconds": elapsed,
        "remaining_wall_seconds": new_protocol["resources"]["total_wall_seconds"] - elapsed,
        "template_sha256": hashlib.sha256(serialized_template).hexdigest(),
        "algorithm_sources": {name: new_sources[name] for name in ALGORITHMS},
        "runtime_versions": copy.deepcopy(new_runtime_versions),
        "resource_change": {
            "parameter": "minimum_free_ram_before_start_bytes",
            "old_bytes": 6 * 1024**3,
            "new_bytes": 2 * 1024**3,
        },
    }
    metadata_bytes = (json.dumps(metadata, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    planned_bytes = (
        sum(path.stat().st_size for path, _ in plan.values()) + len(serialized_template) + len(metadata_bytes)
    )
    if planned_bytes > new_protocol["resources"]["maximum_new_output_bytes"]:
        raise ValueError("adoption_output_budget_exceeded")
    new.mkdir()  # Exclusive creation after every producer/compatibility validation.
    for name, (source, expected) in plan.items():
        _no_links(source)
        destination = new / name
        _no_links(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with source.open("rb") as incoming, destination.open("xb") as outgoing:
            shutil.copyfileobj(incoming, outgoing, length=1024**2)
        if digest(destination) != expected:
            raise ValueError("copied_producer_changed_preserve_partial_output")
    verify_outputs(new, template)
    save_json(new / "adopted-checkpoint-template.json", template)
    if digest(new / "adopted-checkpoint-template.json") != metadata["template_sha256"]:
        raise ValueError("saved_template_mismatch")
    save_json(new / "adoption.json", metadata)
    return {"metadata": metadata, "checkpoint_template": template}


def bind_adopted_checkpoint(template, new_registration_sha):
    """Pure outer-anchor binding; pin the input template SHA in the new registration.

    The registrar saves this return value to attempts.json only after freezing the
    registration, then pins the actual checkpoint SHA externally (no hash cycle).
    Consistency checks do not replace an external template anchor or authenticating
    the producer: coordinated edits to an unanchored template cannot be detected.
    """
    _sha(new_registration_sha)
    _public_tree(template)
    if type(template) is not list or len(template) != 2:
        raise ValueError("invalid_adoption_template")
    producers, checkpoints = set(), set()
    for index, row in enumerate(template):
        if type(row) is not dict:
            raise ValueError("invalid_adoption_template")
        original = row.get("original_attempt")
        producer = _sha(row.get("producer_sha256"))
        checkpoints.add(_sha(row.get("producer_checkpoint_sha256")))
        producers.add(producer)
        if (
            type(original) is not dict
            or original.get("stage") != STAGES[index]
            or original.get("status") != "succeeded"
            or original.get("registration_sha256") != producer
        ):
            raise ValueError("invalid_adoption_template_original")
        expected = copy.deepcopy(original)
        expected.update(
            original_attempt=copy.deepcopy(original),
            producer_sha256=producer,
            producer_checkpoint_sha256=row["producer_checkpoint_sha256"],
        )
        expected["evidence_files"] = row.get("evidence_files")
        evidence = row.get("evidence_files")
        if type(evidence) is not dict or not original.get("evidence_files"):
            raise ValueError("invalid_adoption_template_evidence")
        if _canonical(row) != _canonical(expected) or any(
            evidence.get(name) != value for name, value in original["evidence_files"].items()
        ):
            raise ValueError("invalid_adoption_template_receipt_changed")
        if (
            evidence.get("producer-r1/registration.json") != producer
            or evidence.get("producer-r1/attempts.json") != row["producer_checkpoint_sha256"]
        ):
            raise ValueError("invalid_adoption_template_producer_evidence")
        for name, value in evidence.items():
            _name(name)
            _sha(value)
        elapsed = row.get("elapsed_seconds")
        if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
            raise ValueError("invalid_adoption_template_elapsed")
    if len(producers) != 1 or len(checkpoints) != 1 or sum(row["elapsed_seconds"] for row in template) >= 1800:
        raise ValueError("invalid_adoption_template_producer_or_budget")
    ledger = copy.deepcopy(template)
    for row in ledger:
        row["registration_sha256"] = new_registration_sha
    return ledger
