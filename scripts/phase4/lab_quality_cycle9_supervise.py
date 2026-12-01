"""Bound train-only pair preparation and one PairLogit fit in serial Jobs."""

import argparse
import json
import sys
import time
from pathlib import Path

from safeflow.experiment import digest, write_json
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage
from scripts.phase4.lab_quality_cycle5 import PROTOCOL as CYCLE5_PROTOCOL
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle9 import verify_materialization, verify_registration
from scripts.phase4.lab_quality_cycle9_fit import freeze_fit, select_candidate


def run_all(output):
    output = Path(output).resolve()
    _, record, protocol = verify_registration(output)
    if (output / "supervision-registration.json").exists() or (output / "pair-index.json").exists():
        raise ValueError("cycle9 requires fresh registered pair preparation")
    limits = ResourceLimits.from_protocol(read_json(CYCLE5_PROTOCOL)["resources"])
    write_json(output / "supervision-registration.json", {
        "wrapper_sha256": digest(Path(__file__)),
        "supervisor_sha256": digest(ROOT / "scripts/phase4/issue9_supervisor.py"),
        "preparation_registration_sha256": digest(output / "preparation-registration.json"),
        "protocol_sha256": record["protocol_sha256"],
        "status": "registered_before_cycle9_preparation_and_fit",
    })
    started = time.monotonic()
    preparation = supervise_stage(
        output,
        [sys.executable, "-m", "scripts.phase4.lab_quality_cycle9", "--materialize", str(output)],
        limits=limits, stage="prepare-tail-pairs", total_started=started, is_fit=False,
    )
    write_json(output / "supervision-summary.json", {
        "preparation": preparation, "fit": None, "fit_attempts_consumed": 0,
        "maximum_new_fit_attempts": protocol["maximum_new_fit_attempts"],
    })
    if preparation["status"] != "succeeded":
        raise RuntimeError(f"cycle9 pair preparation incomplete: {preparation['reason']}")
    verify_materialization(output)
    freeze_fit(output)
    print(json.dumps({"stage": "prepare-tail-pairs", "resource_report": preparation},
                     ensure_ascii=False), flush=True)
    fit = supervise_stage(
        output,
        [sys.executable, "-m", "scripts.phase4.lab_quality_cycle9_fit", "--fit", str(output)],
        limits=limits, stage="fit-tail_pairlogit_85_catboost", total_started=started, is_fit=True,
    )
    write_json(output / "supervision-summary.json", {
        "preparation": preparation, "fit": fit, "fit_attempts_consumed": 1,
        "maximum_new_fit_attempts": protocol["maximum_new_fit_attempts"],
    })
    print(json.dumps({"stage": "fit-tail_pairlogit_85_catboost", "resource_report": fit},
                     ensure_ascii=False), flush=True)
    return select_candidate(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-all", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run_all(args.run_all), ensure_ascii=False))


if __name__ == "__main__":
    main()
