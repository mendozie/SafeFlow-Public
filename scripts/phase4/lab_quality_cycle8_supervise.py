"""Run four registered cycle-8 attempts in serial bounded Windows Jobs."""

import argparse
import json
import sys
import time
from pathlib import Path

from safeflow.experiment import digest, write_json
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage
from scripts.phase4.lab_quality_cycle5 import PROTOCOL as CYCLE5_PROTOCOL
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle8_fit import (
    CANDIDATES,
    select_candidate,
    verify_freeze,
)


def run_all(output):
    output = Path(output).resolve()
    _, frozen, protocol = verify_freeze(output)
    if (protocol["maximum_new_outer_fit_attempts"] != len(CANDIDATES)
            or any((output / "candidates" / name).exists() for name in CANDIDATES)
            or (output / "supervision-registration.json").exists()):
        raise ValueError("cycle8 requires four fresh once-only attempts")
    limits = ResourceLimits.from_protocol(read_json(CYCLE5_PROTOCOL)["resources"])
    write_json(output / "supervision-registration.json", {
        "wrapper_sha256": digest(Path(__file__)),
        "supervisor_sha256": digest(ROOT / "scripts/phase4/issue9_supervisor.py"),
        "fit_registration_sha256": digest(output / "fit-preregistration.json"),
        "protocol_sha256": frozen["protocol_sha256"],
        "status": "registered_before_any_cycle8_fit",
    })
    started = time.monotonic()
    reports = []
    for name in CANDIDATES:
        report = supervise_stage(
            output,
            [sys.executable, "-m", "scripts.phase4.lab_quality_cycle8_fit",
             "--fit", str(output), name],
            limits=limits, stage=f"fit-{name}", total_started=started, is_fit=True,
        )
        reports.append(report)
        write_json(output / "supervision-summary.json", {
            "reports": reports,
            "attempts_consumed": len(reports),
            "resource_succeeded": sum(row["status"] == "succeeded" for row in reports),
            "maximum_new_outer_fit_attempts": protocol["maximum_new_outer_fit_attempts"],
            "maximum_new_inner_classifier_fits": protocol["maximum_new_inner_classifier_fits"],
        })
        state_path = output / "candidates" / name / "state.json"
        complete = (state_path.exists() and read_json(state_path)
                    == {"status": "complete", "candidate_id": name})
        safe_continuation = (
            report["status"] == "incomplete"
            and report["returncode"] == 0
            and report["reason"] == "descendants_after_worker_exit"
            and report["limit_exceeded"] is None
            and report["monitor_error"] is None
            and report["descendants_after_cleanup"] is False
            and complete
        )
        if report["status"] != "succeeded" and not safe_continuation:
            raise RuntimeError(f"cycle8 fit {name} incomplete: {report['reason']}")
        if not complete:
            raise RuntimeError(f"cycle8 fit {name} did not save a complete model")
        reload_path = output / "candidates" / name / "reload.json"
        if not reload_path.exists() or read_json(reload_path)["verified"] is not True:
            raise RuntimeError(f"cycle8 fit {name} lacks worker-owned reload verification")
        print(json.dumps({"candidate": name, "resource_report": report,
                          "exploratory_only": safe_continuation}, ensure_ascii=False), flush=True)
    return select_candidate(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-all", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run_all(args.run_all), ensure_ascii=False))


if __name__ == "__main__":
    main()
