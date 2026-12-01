"""Describe frozen nominal scores; private intent is used only for post-fit audit."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from scripts.phase4.lab_quality_cycle13 import load_public_inputs


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    output = parser.parse_args().run.resolve()
    registration = read(output / "registration.json")
    parent = Path(registration["cycle7_path"])
    records = read(parent / "worlds/nominal/datasets.json")
    metadata = {}
    for record in records:
        group = record["dataset_id"]
        inputs = load_public_inputs(parent, registration["cycle5_path"], "nominal", record)
        audits = read(output / "worlds/nominal/datasets.json")
        audit_record = next(row for row in audits if row["dataset_id"] == group)
        audit_path = output / "worlds/nominal" / audit_record["audit"]
        if digest(audit_path) != audit_record["audit_sha256"]:
            raise ValueError("Private audit changed")
        intents = {row["case_id"]: row["owner_intent"] for row in read(audit_path)["generation"]["private_cases"]}
        first = {}
        for event in sorted(inputs["events"], key=lambda e: (e["occurred_at"], e["event_seq"])):
            case = inputs["case_ids"][event["event_id"]]
            first.setdefault(case, event["event_id"])
            metadata[group, event["event_id"]] = (
                intents[case],
                first[case] == event["event_id"],
                event["recipient_new"],
            )
    directories = {"paired_cycle8": Path(registration["cycle8_path"]) / "candidates/heads_85_xgb"}
    directories.update({p.name: p for p in (output / "candidates").iterdir() if p.is_dir()})
    result, identities = {}, None
    for name, directory in directories.items():
        manifest = read(directory / "manifest.json")
        score_path = directory / "validation-controls.npz"
        if digest(score_path) != manifest["controls_sha256"]:
            raise ValueError("Frozen controls changed")
        with np.load(score_path, allow_pickle=False) as saved:
            keys = list(zip(saved["nominal_groups"], saved["nominal_event_ids"], strict=True))
            if identities is not None and keys != identities:
                raise ValueError("Paired event order changed")
            identities = keys
            truth = saved["nominal_truth"].astype(bool)
            predicted = (
                saved["nominal_scores"] >= manifest["selection"]["threshold"]
                if manifest["selection"]["feasible"]
                else np.zeros(len(keys), dtype=bool)
            )
            intent, first, new_recipient = map(np.array, zip(*(metadata[key] for key in keys), strict=True))
            masks = {
                "APP": truth & (intent == "manipulated"),
                "ATO": truth & (intent == "genuine"),
                "first_case_fraud": truth & first,
                "first_case_APP": truth & first & (intent == "manipulated"),
                "first_case_ATO": truth & first & (intent == "genuine"),
                "lawful_all": ~truth,
                "lawful_first_case": ~truth & first,
                "lawful_new_recipient": ~truth & new_recipient,
            }
            if int(masks["APP"].sum() + masks["ATO"].sum()) != int(truth.sum()):
                raise ValueError("Unknown fraud intent")
            result[name] = {
                "controls_sha256": digest(score_path),
                "slices": {
                    label: {
                        "total": int(mask.sum()),
                        "alerts": int((mask & predicted).sum()),
                        "alert_rate": float(predicted[mask].mean()) if mask.any() else None,
                    }
                    for label, mask in masks.items()
                },
            }
    document = {
        "scope": "nominal validation at each frozen threshold; descriptive post-fit audit, not selection",
        "first_definition": "earliest public payment of the full case, including events before validation",
        "lawful_new_definition": "public recipient_new=true and ground-truth lawful; not an empirically matched cohort",
        "candidates": result,
    }
    (output / "nominal-slices-detailed.json").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(document, indent=2))


if __name__ == "__main__":
    main()
