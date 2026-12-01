"""Apply the frozen cycle-4 nominal and stress gates without retuning."""

import argparse
import json
from pathlib import Path

from safeflow.experiment import digest, write_json
from scripts.phase4.lab_quality_cycle3 import read_json
from scripts.phase4.lab_quality_cycle4_fit import ADDENDUM, CANDIDATES, PROTOCOL, _verify_fit_freeze


def select(output):
    output = Path(output).resolve()
    parent, records, stress_records, fit = _verify_fit_freeze(output)
    addendum = read_json(ADDENDUM)
    if addendum["fit_schedule"] != list(CANDIDATES):
        raise ValueError("frozen candidate order differs")
    rows = []
    for name in CANDIDATES:
        directory = output / "candidates" / name
        if read_json(directory / "state.json")["status"] != "complete":
            raise ValueError(f"candidate incomplete: {name}")
        manifest = read_json(directory / "manifest.json")
        reload = read_json(directory / "reload.json")
        if (not reload["verified"] or any(value["max_abs_error"] != 0 for value in reload["parity"].values())
                or manifest["protocol_sha256"] != parent["protocol_sha256"]
                or manifest["addendum_sha256"] != fit["addendum_sha256"]
                or manifest["pipeline_sha256"] != digest(directory / "pipeline.joblib")
                or manifest["controls_sha256"] != digest(directory / "validation-controls.npz")):
            raise ValueError(f"candidate provenance or reload failed: {name}")
        nominal = manifest["validation_and_stress"]["new_nominal"]
        rapid = manifest["validation_and_stress"]["new_lawful_rapid_attacker_slow"]
        single = manifest["validation_and_stress"]["single_use"]
        groups = nominal["by_group"]
        if len(groups) != 6 or len(rapid["by_group"]) != 6 or set(single["by_group"]) != {
            row["name"] for row in read_json(PROTOCOL)["development_generated_stress"]["groups"]
        }:
            raise ValueError("incomplete fixed development/stress group report")
        origin_new = manifest["trained_world"] == "new"
        nominal_eligible = origin_new and manifest["selection"]["feasible"] and nominal["all_groups_passed"]
        min_recall = min(row["recall"] for row in groups.values())
        worst_fpr = max(row["false_positive_rate"] for row in groups.values())
        rows.append({
            "candidate": name, "trained_world": manifest["trained_world"],
            "manifest_sha256": digest(directory / "manifest.json"),
            "reload_sha256": digest(directory / "reload.json"),
            "threshold": manifest["selection"]["threshold"],
            "fpr_precision_operating_point_feasible": manifest["selection"]["feasible"],
            "new_nominal_all_groups_passed": nominal["all_groups_passed"],
            "new_nominal_min_recall": min_recall,
            "new_nominal_worst_fpr": worst_fpr,
            "rapid_lawful_slow_attacker_all_groups_passed": rapid["all_groups_passed"],
            "single_use_all_groups_passed": single["all_groups_passed"],
            "nominal_eligible_for_global_selection": nominal_eligible,
            "realistic_stress_all_groups_passed": rapid["all_groups_passed"] and single["all_groups_passed"],
            "new_nominal_groups": groups,
            "rapid_lawful_slow_attacker_groups": rapid["by_group"],
            "single_use_groups": single["by_group"],
            "error_slices": {
                "new_nominal": manifest["error_slices"]["new_nominal"],
                "single_use": manifest["error_slices"]["single_use"],
            },
        })
    eligible = [row for row in rows if row["nominal_eligible_for_global_selection"]]
    order = {"new_70": 0, "new_79": 1}
    winner = max(eligible, key=lambda row: (
        row["new_nominal_min_recall"], -row["new_nominal_worst_fpr"],
        row["threshold"], -order[row["candidate"]],
    )) if eligible else None
    stress_passed = winner is not None and winner["realistic_stress_all_groups_passed"]
    result = {
        "status": ("no_nominal_quality_candidate" if winner is None else
                   "selected_but_stress_failed" if not stress_passed else "fresh_final_gate_open"),
        "selection_rule": addendum["final_selection"],
        "fresh_final_opening_rule": addendum["fresh_final_opening_gate"],
        "protocol_sha256": parent["protocol_sha256"],
        "addendum_sha256": fit["addendum_sha256"],
        "fit_runner_sha256": fit["fit_runner_sha256"],
        "report_source_sha256": digest(Path(__file__)),
        "paired_group_hashes": {row["dataset_id"]: row["matrix_sha256"] for row in records},
        "single_use_group_hashes": {row["name"]: row["stress_matrix_sha256"] for row in stress_records},
        "candidate_order": list(CANDIDATES),
        "candidates": rows,
        "selected_candidate": winner["candidate"] if winner else None,
        "selected_threshold": winner["threshold"] if winner else None,
        "fresh_final_gate_open": stress_passed,
        "fresh_final_generated": False,
    }
    destination = output / "selection.json"
    if destination.exists():
        raise ValueError("cycle4 selection already written; preserve prior report")
    write_json(destination, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = select(args.output)
    print(json.dumps({"status": report["status"], "selected": report["selected_candidate"],
                      "fresh_final_gate_open": report["fresh_final_gate_open"]}))


if __name__ == "__main__":
    main()
