"""Run registered cycle-11 projections and one fit in bounded Windows Jobs."""

import argparse
import json
import sys
import time
from pathlib import Path

from safeflow.experiment import digest, write_json
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage
from scripts.phase4.lab_quality_cycle5 import PROTOCOL as CYCLE5_PROTOCOL
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle11 import WORLDS, verify_registration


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
        raise ValueError("cycle11 requires untouched registered output before preparation")
    if protocol["candidate"]["maximum_outer_fit_attempts"] != 1:
        raise ValueError("cycle11 one-fit bound changed")
    limits = ResourceLimits.from_protocol(read_json(CYCLE5_PROTOCOL)["resources"])
    write_json(
        output / "supervision-registration.json",
        {
            "status": "registered_before_any_cycle11_projection_or_fit",
            "wrapper_sha256": digest(Path(__file__)),
            "supervisor_sha256": digest(ROOT / "scripts/phase4/issue9_supervisor.py"),
            "registration_sha256": digest(output / "registration.json"),
            "protocol_sha256": registered["protocol_sha256"],
            "stages": [
                *(f"prepare-{kind}" for kind in WORLDS),
                "freeze-preparation",
                "freeze-fit",
                "fit",
                "selection",
            ],
        },
    )
    started = time.monotonic()
    reports = []
    stages = [
        *(
            (f"prepare-{kind}", "scripts.phase4.lab_quality_cycle11", ["--prepare-world", str(output), kind], False)
            for kind in WORLDS
        ),
        ("freeze-preparation", "scripts.phase4.lab_quality_cycle11", ["--finish-preparation", str(output)], False),
        ("freeze-fit", "scripts.phase4.lab_quality_cycle11_fit", ["--freeze", str(output)], False),
        ("fit", "scripts.phase4.lab_quality_cycle11_fit", ["--fit", str(output)], True),
        ("selection", "scripts.phase4.lab_quality_cycle11_fit", ["--select", str(output)], False),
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
                "status": "complete" if stage == "selection" and report["status"] == "succeeded" else "incomplete",
                "reports": reports,
                "stages_finished": len(reports),
                "maximum_outer_fit_attempts": 1,
                "maximum_inner_classifier_fits": 2,
                "fit_attempts_consumed": int((output / "candidates/global_context_96_heads_xgb").exists()),
                "all_resources_succeeded": all(row["status"] == "succeeded" for row in reports),
            },
        )
        if report["status"] != "succeeded":
            raise RuntimeError(f"cycle11 {stage} incomplete: {report['reason']}")
        print(json.dumps({"stage": stage, "status": "succeeded"}, ensure_ascii=False), flush=True)
    return read_json(output / "selection.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-all", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run_all(args.run_all), ensure_ascii=False))


if __name__ == "__main__":
    main()
