"""Run two registered density fits in serial bounded Windows Jobs."""

import argparse
import json
import sys
import time
from pathlib import Path

from safeflow.experiment import digest, write_json
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage
from scripts.phase4.lab_quality_cycle5 import PROTOCOL as CYCLE5_PROTOCOL
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle7 import PROTOCOL
from scripts.phase4.lab_quality_cycle7_fit import (
    CANDIDATES,
    select_candidate,
    verify_fit_freeze,
)


def run_all(output):
    output = Path(output).resolve()
    verify_fit_freeze(output)
    protocol = read_json(PROTOCOL)
    if (protocol["maximum_new_fit_attempts"] != len(CANDIDATES)
            or [row["name"] for row in protocol["candidates"]] != list(CANDIDATES)):
        raise ValueError("cycle7 two-candidate schedule changed")
    if any((output / "candidates" / name).exists() for name in CANDIDATES):
        raise ValueError("cycle7 requires fresh candidate attempts")
    limits = ResourceLimits.from_protocol(read_json(CYCLE5_PROTOCOL)["resources"])
    write_json(output / "supervision-registration.json", {
        "wrapper_sha256": digest(Path(__file__)),
        "supervisor_sha256": digest(ROOT / "scripts/phase4/issue9_supervisor.py"),
        "fit_registration_sha256": digest(output / "fit-preregistration.json"),
        "protocol_sha256": digest(PROTOCOL),
        "status": "registered_before_any_cycle7_fit",
    })
    started = time.monotonic()
    reports = []
    for name in CANDIDATES:
        report = supervise_stage(
            output,
            [sys.executable, "-m", "scripts.phase4.lab_quality_cycle7_fit",
             "--fit", str(output), name],
            limits=limits, stage=f"fit-{name}", total_started=started, is_fit=True,
        )
        reports.append(report)
        write_json(output / "supervision-summary.json", {
            "reports": reports,
            "completed": sum(row["status"] == "succeeded" for row in reports),
            "maximum_completed_new_fits": protocol["maximum_new_fit_attempts"],
        })
        if report["status"] != "succeeded":
            raise RuntimeError(f"cycle7 fit {name} incomplete: {report['reason']}")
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
