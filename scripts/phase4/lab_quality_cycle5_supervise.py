"""Run the five registered cycle-5 fits under one bounded Windows Job."""

import argparse
import json
import sys
import time
from pathlib import Path

from safeflow.experiment import digest, write_json
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage
from scripts.phase4.lab_quality_cycle5 import PROTOCOL, ROOT, read_json
from scripts.phase4.lab_quality_cycle5_fit import CANDIDATES, _verify_fit_freeze, select_candidate


def run_all(output):
    output = Path(output).resolve()
    _verify_fit_freeze(output)
    protocol = read_json(PROTOCOL)
    if protocol["model_comparison"]["schedule"] != list(CANDIDATES):
        raise ValueError("cycle5 candidate order differs from prefit registration")
    if any((output / "candidates" / name).exists() for name in CANDIDATES):
        raise ValueError("cycle5 fit schedule requires fresh candidate attempts")
    limits = ResourceLimits.from_protocol(protocol["resources"])
    write_json(output / "supervision-registration.json", {
        "wrapper_sha256": digest(Path(__file__)),
        "supervisor_sha256": digest(ROOT / "scripts/phase4/issue9_supervisor.py"),
        "fit_registration_sha256": digest(output / "fit-preregistration.json"),
        "protocol_sha256": digest(PROTOCOL),
        "status": "registered_before_any_cycle5_fit",
    })
    started = time.monotonic()
    reports = []
    for name in CANDIDATES:
        report = supervise_stage(
            output,
            [sys.executable, "-m", "scripts.phase4.lab_quality_cycle5_fit",
             "--fit", str(output), name],
            limits=limits, stage=f"fit-{name}", total_started=started, is_fit=True,
        )
        reports.append(report)
        write_json(output / "supervision-summary.json", {
            "reports": reports,
            "completed": sum(row["status"] == "succeeded" for row in reports),
            "maximum_completed_new_fits": protocol["resources"]["maximum_completed_new_fits"],
        })
        if report["status"] != "succeeded":
            raise RuntimeError(f"cycle5 fit {name} incomplete: {report['reason']}")
        print(json.dumps({"candidate": name, "resource_report": report},
                         ensure_ascii=False), flush=True)
    return select_candidate(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-all", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run_all(args.run_all), ensure_ascii=False))


if __name__ == "__main__":
    main()
