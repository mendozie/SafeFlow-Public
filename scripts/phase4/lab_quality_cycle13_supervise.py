"""Run registered cycle-13 projections and up to three fixed fits in bounded Windows Jobs."""

import argparse
import json
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from safeflow.experiment import digest, write_json
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle13 import WORLDS, candidate_plan, verify_registration


def deadline_limits(resources, deadline, *, now=None, reserve_seconds=600):
    stamp = datetime.fromisoformat(deadline)
    now = now or datetime.now(timezone.utc)
    if stamp.tzinfo is None or now.tzinfo is None or reserve_seconds < 0:
        raise ValueError("cycle13 invalid aware deadline or cleanup reserve")
    remaining = (stamp - now).total_seconds() - reserve_seconds
    if remaining <= 0:
        raise ValueError("cycle13 absolute deadline cleanup reserve reached")
    limits = ResourceLimits.from_protocol(resources)
    return replace(
        limits,
        total_wall_seconds=min(limits.total_wall_seconds, remaining),
        per_fit_wall_seconds=min(limits.per_fit_wall_seconds, remaining),
    )


def run_all(output):
    output = Path(output).resolve()
    registered, protocol = verify_registration(output, full_parent=True)
    if (
        (output / "supervision-registration.json").exists()
        or (output / "worlds-index.json").exists()
        or (output / "fit-preregistration.json").exists()
        or (output / "candidates").exists()
        or (output / "selection.json").exists()
        or any((output / "worlds" / kind).exists() for kind in WORLDS)
    ):
        raise ValueError("cycle13 requires untouched registered output before preparation")
    candidates = candidate_plan(protocol)
    primary = protocol["primary_candidate"]
    names = [primary, *(name for name in candidates if name != primary)]
    limits = deadline_limits(protocol["resources"], protocol["deadline_utc"])
    started = time.monotonic()
    write_json(
        output / "supervision-registration.json",
        {
            "status": "registered_before_any_cycle13_projection_or_fit",
            "wrapper_sha256": digest(Path(__file__)),
            "supervisor_sha256": digest(ROOT / "scripts/phase4/issue9_supervisor.py"),
            "registration_sha256": digest(output / "registration.json"),
            "protocol_sha256": registered["protocol_sha256"],
            "deadline_utc": protocol["deadline_utc"],
            "cleanup_reserve_seconds": 600,
            "stages": [
                *(f"prepare-{kind}" for kind in WORLDS),
                "freeze-preparation",
                "freeze-fit",
                *(f"fit-{name}" for name in names),
                "selection",
                "sensitivity",
            ],
        },
    )
    reports = []
    stages = [
        *(
            (f"prepare-{kind}", "scripts.phase4.lab_quality_cycle13", ["--prepare-world", str(output), kind], False)
            for kind in WORLDS
        ),
        ("freeze-preparation", "scripts.phase4.lab_quality_cycle13", ["--finish-preparation", str(output)], False),
        ("freeze-fit", "scripts.phase4.lab_quality_cycle13_fit", ["--freeze", str(output)], False),
        *(
            (f"fit-{name}", "scripts.phase4.lab_quality_cycle13_fit", ["--fit", str(output), name], True)
            for name in names
        ),
        ("selection", "scripts.phase4.lab_quality_cycle13_fit", ["--select", str(output)], False),
        ("sensitivity", "scripts.phase4.lab_quality_cycle13_sensitivity", ["--run", str(output)], False),
    ]
    for stage, module, args, is_fit in stages:
        report = supervise_stage(
            output,
            [sys.executable, "-m", module, *args],
            limits=limits,
            stage=stage,
            total_started=started,
            is_fit=is_fit,
        )
        reports.append(report)
        write_json(
            output / "supervision-summary.json",
            {
                "status": "complete" if stage == "sensitivity" and report["status"] == "succeeded" else "incomplete",
                "reports": reports,
                "stages_finished": len(reports),
                "maximum_outer_fit_attempts": len(names),
                "maximum_inner_classifier_fits": 2 * len(names),
                "fit_attempts_consumed": sum((output / "candidates" / name).exists() for name in names),
                "all_resources_succeeded": all(row["status"] == "succeeded" for row in reports),
            },
        )
        if report["status"] != "succeeded":
            raise RuntimeError(f"cycle13 {stage} incomplete: {report['reason']}")
        print(json.dumps({"stage": stage, "status": "succeeded"}, ensure_ascii=False), flush=True)
    return read_json(output / "selection.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-all", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run_all(args.run_all), ensure_ascii=False))


if __name__ == "__main__":
    main()
