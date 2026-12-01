"""Owned supervised stage; scientific interfaces are imported only after validation."""

import importlib
from pathlib import Path

from scripts.phase4.event_v2_run import load_checkpoint, save_json, verify_outputs
from scripts.phase4.event_v2_worker import validate_supervisor
from scripts.phase4.receiver_study_run import arguments, authorize_stage, validate_registered_run


def run_worker(output, stage, registration_sha256, checkpoint_sha256):
    output = Path(output).resolve(strict=True)
    ledger = load_checkpoint(output / "attempts.json", checkpoint_sha256, registration_sha256)
    if not ledger:
        raise ValueError("registered_supervisor_ancestor_required")
    validate_supervisor(ledger[-1], stage)
    protocol, _, _ = validate_registered_run(output, registration_sha256)
    prior = ledger[:-1]
    authorize_stage(stage, protocol, prior, verify_outputs(output, prior))
    return dispatch_stage(output, stage, protocol)


def dispatch_stage(output, stage, protocol):
    """Call only the registered interface, treating failed controls as failure."""
    interfaces = {
        "development": ("world", "development_checks"),
        "sources": ("world", "source_stage"),
        "controls": ("diagnostics", "controls_stage"),
        "frontier": ("diagnostics", "frontier_stage"),
        "report": ("report", "report_stage"),
    }
    if stage not in interfaces:
        raise ValueError("unknown_stage")
    module, name = interfaces[stage]
    function = getattr(importlib.import_module(f"scripts.phase4.receiver_study_{module}"), name)
    result = function(protocol) if stage == "development" else function(output, protocol)
    if type(result) is not dict or result.get("status") != "passed":
        raise ValueError("stage_result_passed_required")
    save_json(output / stage / ("checks.json" if stage == "development" else "worker-result.json"), result)
    return 0


if __name__ == "__main__":
    raise SystemExit(run_worker(**arguments()))
