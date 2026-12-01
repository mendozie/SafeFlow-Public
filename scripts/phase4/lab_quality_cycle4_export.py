"""Export rejected development scores and aligned public streams for the lab."""

import argparse
import json
import shutil
from pathlib import Path

import numpy as np

from safeflow.experiment import digest, write_json, write_jsonl
from safeflow.research_selection import apply_operating_point
from scripts.phase4.lab_quality_cycle3 import read_json, read_jsonl
from scripts.phase4.lab_quality_cycle4 import CYCLE3_PROTOCOL, PROTOCOL
from scripts.phase4.lab_quality_cycle4_fit import _verify_fit_freeze
from scripts.phase4.lab_quality_financial_world import financial_overlay

DIAGNOSTIC_CANDIDATES = ("new_70", "new_79")


def export(output):
    output = Path(output).resolve()
    parent, records, _, _ = _verify_fit_freeze(output)
    selection = read_json(output / "selection.json")
    if selection["status"] != "no_nominal_quality_candidate" or selection["fresh_final_gate_open"]:
        raise ValueError("this exporter is only for the rejected cycle4 development run")
    destination = output / "lab-export-rejected-development"
    if destination.exists():
        raise ValueError("export already exists; preserve prior version")
    destination.mkdir()
    cycle3 = read_json(CYCLE3_PROTOCOL)
    manifests = {name: read_json(output / "candidates" / name / "manifest.json")
                 for name in DIAGNOSTIC_CANDIDATES}
    controls = {name: np.load(output / "candidates" / name / "validation-controls.npz",
                              allow_pickle=False) for name in DIAGNOSTIC_CANDIDATES}
    exported = []
    try:
        for record in records:
            group = f"{record['prevalence']}:{record['seed']}"
            source = Path(parent["h3_source"]) / "datasets" / record["dataset_id"]
            events = read_jsonl(source / "events.jsonl")
            truth = read_jsonl(source / "truth.jsonl")
            cases = read_json(source / "case-ids.json")
            world = read_json(source / "world.json")
            overlay = financial_overlay(
                events, truth, cases, world, seed=cycle3["financial_seed"],
                goal_mixes=cycle3["causal_world"]["goal_mixes"],
                initial_typical_multiplier=cycle3["causal_world"]["initial_typical_multiplier"],
                weekly_credit_typical_multiplier=cycle3["causal_world"]["weekly_credit_typical_multiplier"],
            )
            public = overlay["events"]
            if [event["event_id"] for event in public] != [row["event_id"] for row in truth]:
                raise ValueError("public and private event identities differ")
            with np.load(output / record["matrix"], allow_pickle=False) as matrix:
                if matrix["event_ids"].tolist() != [event["event_id"] for event in public]:
                    raise ValueError("exported event order differs from candidate matrix")
                validation_ids = matrix["event_ids"][matrix["part"] == "validation"].tolist()
                validation_cases = matrix["case_ids"][matrix["part"] == "validation"].tolist()
                validation_labels = matrix["is_fraud"][matrix["part"] == "validation"].tolist()
            folder = destination / record["dataset_id"]
            folder.mkdir()
            public_path = folder / "public-events.jsonl"
            truth_path = folder / "private-truth.jsonl"
            write_jsonl(public_path, public)
            shutil.copyfile(source / "truth.jsonl", truth_path)
            prediction_files = {}
            for candidate in DIAGNOSTIC_CANDIDATES:
                saved = controls[candidate]
                mask = saved["new_nominal_groups"] == group
                ids = saved["new_nominal_event_ids"][mask].tolist()
                case_ids = saved["new_nominal_case_ids"][mask].tolist()
                labels = saved["new_nominal_truth"][mask].tolist()
                scores = saved["new_nominal_scores"][mask].tolist()
                if (ids != validation_ids or case_ids != validation_cases or labels != validation_labels):
                    raise ValueError("prediction and validation row order differ")
                choice = manifests[candidate]["selection"]
                decisions = apply_operating_point(choice, scores)
                rows = [
                    {"event_id": eid, "case_id": cid, "part": "validation", "score": score,
                     "flagged": decision["flagged"], "candidate_id": candidate,
                     "threshold": choice["threshold"], "operating_point_feasible": choice["feasible"]}
                    for eid, cid, score, decision in zip(ids, case_ids, scores, decisions, strict=True)
                ]
                predictions = folder / f"predictions-{candidate}.jsonl"
                write_jsonl(predictions, rows)
                prediction_files[candidate] = {
                    "path": predictions.relative_to(destination).as_posix(),
                    "sha256": digest(predictions), "rows": len(rows),
                    "model_sha256": manifests[candidate]["pipeline_sha256"],
                    "manifest_sha256": digest(output / "candidates" / candidate / "manifest.json"),
                    "threshold": choice["threshold"],
                    "operating_point_feasible": choice["feasible"],
                }
            exported.append({
                "dataset_id": record["dataset_id"], "group": group,
                "public_events": {"path": public_path.relative_to(destination).as_posix(),
                                  "sha256": digest(public_path), "rows": len(public)},
                "private_truth": {"path": truth_path.relative_to(destination).as_posix(),
                                  "sha256": digest(truth_path), "rows": len(truth)},
                "predictions": prediction_files,
                "scored_part": "validation", "scored_rows": len(validation_ids),
                "paired_matrix_sha256": record["matrix_sha256"],
            })
    finally:
        for saved in controls.values():
            saved.close()
    manifest = {
        "status": "research_rejected_development_only",
        "quality_goal_met": False,
        "bank_activation_allowed": False,
        "selection_sha256": digest(output / "selection.json"),
        "protocol_sha256": digest(PROTOCOL),
        "source_sha256": digest(Path(__file__)),
        "model_scores_are_validation_only": True,
        "full_public_stream_includes_causal_history_and_non_scored_parts": True,
        "truth_is_separate_private_file": True,
        "groups": exported,
    }
    write_json(destination / "manifest.json", manifest)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = export(args.output)
    print(json.dumps({"status": result["status"], "groups": len(result["groups"])}, ensure_ascii=False))


if __name__ == "__main__":
    main()
