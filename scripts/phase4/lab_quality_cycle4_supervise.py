"""Run the four registered cycle-4 fits in bounded Windows Job workers."""

import argparse
import json
import sys
import time
from pathlib import Path

from safeflow.experiment import digest, write_json
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage
from scripts.phase4.lab_quality_cycle3 import read_json
from scripts.phase4.lab_quality_cycle4 import ROOT
from scripts.phase4.lab_quality_cycle4_fit import ADDENDUM, CANDIDATES, _verify_fit_freeze


def run_all(output):
    output = Path(output).resolve()
    _verify_fit_freeze(output)
    protocol = read_json(ADDENDUM)
    if protocol["fit_schedule"] != list(CANDIDATES):
        raise ValueError("registered fit order differs")
    if any((output / "candidates" / name).exists() for name in CANDIDATES):
        raise ValueError("fresh candidate schedule required; retain existing attempts")
    limits = ResourceLimits.from_protocol(protocol["resources"])
    write_json(output / "supervision-registration.json", {
        "wrapper_sha256": digest(Path(__file__)),
        "supervisor_sha256": digest(ROOT / "scripts/phase4/issue9_supervisor.py"),
        "fit_registration_sha256": digest(output / "fit-preregistration.json"),
        "addendum_sha256": digest(ADDENDUM),
        "status": "registered_before_any_cycle4_fit",
    })
    started = time.monotonic()
    reports = []
    for name in protocol["fit_schedule"]:
        report = supervise_stage(
            output,
            [sys.executable, "-m", "scripts.phase4.lab_quality_cycle4_fit", "--fit", str(output), name],
            limits=limits, stage=f"fit-{name}", total_started=started, is_fit=True,
        )
        reports.append(report)
        write_json(output / "supervision-summary.json", {
            "reports": reports,
            "completed": sum(row["status"] == "succeeded" for row in reports),
            "maximum_completed_new_fits": protocol["resources"]["maximum_completed_new_fits"],
        })
        if report["status"] != "succeeded":
            raise RuntimeError(f"fit {name} incomplete: {report['reason']}")
        print(json.dumps({"candidate": name, "resource_report": report}, ensure_ascii=False), flush=True)
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-all", type=Path, required=True)
    args = parser.parse_args()
    run_all(args.run_all)


if __name__ == "__main__":
    main()
