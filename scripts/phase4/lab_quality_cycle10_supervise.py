"""Run cycle-10 generation, public projections and the one fit in serial Jobs."""

import argparse
import json
import sys
import time
from pathlib import Path

from safeflow.experiment import digest, write_json
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage
from scripts.phase4.lab_quality_cycle5 import PROTOCOL as CYCLE5_PROTOCOL
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle10 import (
    NEW_IDS,
    PROTOCOL,
    TRAINING_WORLDS,
    verify_registration,
)
from scripts.phase4.lab_quality_cycle10_fit import CANDIDATE


def run_all(output):
    output = Path(output).resolve()
    registered, protocol = verify_registration(output, full_parent=True)
    if (
        (output / "supervision-registration.json").exists()
        or (output / "h3/datasets.json").exists()
        or (output / "candidates" / CANDIDATE).exists()
    ):
        raise ValueError("cycle10 requires fresh registered generation and fit")
    limits = ResourceLimits.from_protocol(read_json(CYCLE5_PROTOCOL)["resources"])
    write_json(
        output / "supervision-registration.json",
        {
            "status": "registered_before_any_cycle10_generation_or_fit",
            "wrapper_sha256": digest(Path(__file__)),
            "supervisor_sha256": digest(ROOT / "scripts/phase4/issue9_supervisor.py"),
            "registration_sha256": digest(output / "registration.json"),
            "protocol_sha256": digest(PROTOCOL),
            "old_cycle7_path": registered["cycle7_path"],
            "maximum_new_outer_fit_attempts": 1,
            "maximum_new_inner_classifier_fits": 2,
        },
    )
    started = time.monotonic()
    reports = []

    def stage(name, module, *arguments, fit=False):
        report = supervise_stage(
            output,
            [sys.executable, "-m", module, *map(str, arguments)],
            limits=limits,
            stage=name,
            total_started=started,
            is_fit=fit,
        )
        reports.append(report)
        write_json(
            output / "supervision-summary.json",
            {
                "reports": reports,
                "stages_consumed": len(reports),
                "fit_attempts_consumed": sum(row["stage"] == "fit" for row in reports),
                "elapsed_total_seconds": time.monotonic() - started,
                "maximum_new_outer_fit_attempts": 1,
                "maximum_new_inner_classifier_fits": 2,
            },
        )
        print(
            json.dumps(
                {
                    "stage": name,
                    "status": report["status"],
                    "reason": report["reason"],
                    "elapsed_seconds": report["elapsed_seconds"],
                }
            ),
            flush=True,
        )
        return report

    for index, name in enumerate(NEW_IDS):
        report = stage(
            f"generate-{index}",
            "scripts.phase4.lab_quality_cycle10",
            "--generate",
            output,
            name,
        )
        if report["status"] != "succeeded":
            raise RuntimeError(f"cycle10 generation {name} incomplete: {report['reason']}")
    report = stage(
        "freeze-generation",
        "scripts.phase4.lab_quality_cycle10",
        "--freeze-generation",
        output,
    )
    if report["status"] != "succeeded":
        raise RuntimeError(f"cycle10 source freeze incomplete: {report['reason']}")
    for world_index, world in enumerate(TRAINING_WORLDS):
        for group_index, name in enumerate(NEW_IDS):
            report = stage(
                f"project-{world_index}-{group_index}",
                "scripts.phase4.lab_quality_cycle10",
                "--project",
                output,
                world,
                name,
            )
            if report["status"] != "succeeded":
                raise RuntimeError(f"cycle10 projection {world}:{name} incomplete: {report['reason']}")
    report = stage(
        "freeze-preparation",
        "scripts.phase4.lab_quality_cycle10",
        "--finish-preparation",
        output,
    )
    if report["status"] != "succeeded":
        raise RuntimeError(f"cycle10 world freeze incomplete: {report['reason']}")
    report = stage(
        "freeze-fit",
        "scripts.phase4.lab_quality_cycle10_fit",
        "--freeze",
        output,
    )
    if report["status"] != "succeeded":
        raise RuntimeError(f"cycle10 fit registration incomplete: {report['reason']}")
    report = stage(
        "fit",
        "scripts.phase4.lab_quality_cycle10_fit",
        "--fit",
        output,
        fit=True,
    )
    candidate = output / "candidates" / CANDIDATE
    complete = (candidate / "state.json").exists() and read_json(candidate / "state.json") == {
        "status": "complete",
        "candidate_id": CANDIDATE,
    }
    safe_exploratory = (
        report["status"] == "incomplete"
        and report["returncode"] == 0
        and report["reason"] == "descendants_after_worker_exit"
        and report["limit_exceeded"] is None
        and report["monitor_error"] is None
        and report["descendants_after_cleanup"] is False
        and complete
    )
    if report["status"] != "succeeded" and not safe_exploratory:
        raise RuntimeError(f"cycle10 fit incomplete: {report['reason']}")
    if not complete or read_json(candidate / "reload.json")["verified"] is not True:
        raise RuntimeError("cycle10 fit did not save a reload-verified model")
    report = stage(
        "selection",
        "scripts.phase4.lab_quality_cycle10_fit",
        "--select",
        output,
    )
    if report["status"] != "succeeded":
        raise RuntimeError(f"cycle10 selection incomplete: {report['reason']}")
    result = read_json(output / "selection.json")
    result["fit_exploratory_only"] = safe_exploratory
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-all", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run_all(args.run_all), ensure_ascii=False))


if __name__ == "__main__":
    main()
