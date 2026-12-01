"""Post-fit cycle14 audit from frozen scores; never trains or selects a threshold."""

import argparse
import json
from pathlib import Path

import numpy as np

from safeflow.experiment import digest, write_json
from scripts.phase4.lab_quality_cycle5 import read_json
from scripts.phase4.lab_quality_cycle14 import parent_rows, public_inputs
from scripts.phase4.lab_quality_cycle14_fit import checked_manifest, verify_fit


def counts(truth, decisions):
    truth, decisions = np.asarray(truth, bool), np.asarray(decisions, bool)
    tp = int((truth & decisions).sum())
    fp = int((~truth & decisions).sum())
    fn = int((truth & ~decisions).sum())
    tn = int((~truth & ~decisions).sum())
    passed = tp + fn > 0 and tn + fp > 0 and tp + fp > 0
    passed = passed and 5 * tp >= 3 * (tp + fn) and 200 * fp <= tn + fp and 2 * tp >= tp + fp
    return {"confusion_matrix": [[tn, fp], [fn, tp]], "passed": bool(passed)}


def decisions(saved, world, choice):
    scores = saved[f"{world}_scores"]
    return scores >= choice["threshold"] if choice["feasible"] else np.zeros(len(scores), bool)


def checked_audit_manifest(output, name, record, protocol, selection):
    path = Path(output) / "candidates" / name / "manifest.json"
    if digest(path) != selection["candidates"][name]["manifest_sha256"]:
        raise ValueError("audit manifest differs from completed selection")
    return checked_manifest(output, name, record, protocol, fresh=True)


def summarize(output):
    output = Path(output).resolve()
    record, protocol, _ = verify_fit(output)
    selection = read_json(output / "selection.json")
    supervision = read_json(output / "supervision-summary.json")
    if supervision["status"] != "completed_development":
        raise ValueError("supervised development has not completed")
    baseline = Path(record["parent"]) / "candidates/instruction_heads_xgb"
    bm = read_json(baseline / "manifest.json")
    if digest(baseline / "validation-controls.npz") != bm["controls_sha256"]:
        raise ValueError("baseline scores changed")
    metadata = {}
    for row in parent_rows(record, "nominal"):
        inputs = public_inputs(record, "nominal", row)
        audit_path = Path(record["parent"]) / "worlds/nominal" / row["audit"]
        if digest(audit_path) != row["audit_sha256"]:
            raise ValueError("post-fit private audit changed")
        intents = {a["case_id"]: a["owner_intent"] for a in read_json(audit_path)["generation"]["private_cases"]}
        first = {}
        for event in inputs["events"]:
            case = inputs["case_ids"][event["event_id"]]
            first.setdefault(case, event["event_id"])
            metadata[row["dataset_id"], event["event_id"]] = (
                intents[case],
                first[case] == event["event_id"],
                event["recipient_new"],
            )
    result = {"candidates": {}, "exact_group_checks": 0, "baseline_manifest_sha256": digest(baseline / "manifest.json")}
    directories = {"paired_cycle13": baseline}
    directories.update(
        {
            name: output / "candidates" / name
            for name, state in selection["candidates"].items()
            if state["status"] == "complete" and state.get("role") != "pilot"
        }
    )
    with np.load(baseline / "validation-controls.npz", allow_pickle=False) as base:
        for name, directory in directories.items():
            manifest = (
                bm if name == "paired_cycle13" else checked_audit_manifest(output, name, record, protocol, selection)
            )
            score_path = directory / "validation-controls.npz"
            if digest(score_path) != manifest["controls_sha256"]:
                raise ValueError("candidate scores changed")
            item = {
                "manifest_sha256": digest(directory / "manifest.json"),
                "controls_sha256": digest(score_path),
                "paired_recall_delta_bootstrap": {},
            }
            with np.load(score_path, allow_pickle=False) as saved:
                for world in protocol["worlds"]:
                    for key in ("truth", "labels", "event_ids", "case_ids", "groups"):
                        if not np.array_equal(saved[f"{world}_{key}"], base[f"{world}_{key}"]):
                            raise ValueError("candidate/baseline identities or labels differ")
                    pred = decisions(saved, world, manifest["selection"])
                    bp = decisions(base, world, bm["selection"])
                    truth = saved[f"{world}_truth"].astype(bool)
                    for group in np.unique(saved[f"{world}_groups"]):
                        mask = saved[f"{world}_groups"] == group
                        actual = counts(truth[mask], pred[mask])
                        expected = manifest["evaluation"][world]["by_group"][str(group)]
                        if any(actual[key] != expected[key] for key in actual):
                            raise ValueError("independent integer gate mismatch")
                        result["exact_group_checks"] += 1
                        if name == "paired_cycle13" or world not in protocol["required_worlds"]:
                            continue
                        mask &= truth
                        _, inverse = np.unique(saved[f"{world}_case_ids"][mask], return_inverse=True)
                        size = np.bincount(inverse)
                        delta = np.bincount(inverse, weights=pred[mask].astype(int) - bp[mask].astype(int))
                        rng = np.random.default_rng(protocol["paired_bootstrap"]["seed"])
                        draws = rng.multinomial(
                            len(size),
                            np.full(len(size), 1 / len(size)),
                            size=protocol["paired_bootstrap"]["replicates"],
                        )
                        estimates = (draws @ delta) / (draws @ size)
                        item["paired_recall_delta_bootstrap"][world + "|" + str(group)] = {
                            "delta": float(delta.sum() / size.sum()),
                            "percentile95": np.quantile(estimates, [0.025, 0.975]).tolist(),
                            "fraud_cases": len(size),
                        }
                keys = zip(saved["nominal_groups"], saved["nominal_event_ids"], strict=True)
                intent, first, new = map(np.asarray, zip(*(metadata[key] for key in keys), strict=True))
                truth = saved["nominal_truth"].astype(bool)
                pred = decisions(saved, "nominal", manifest["selection"])
                masks = {
                    "APP": truth & (intent == "manipulated"),
                    "ATO": truth & (intent == "genuine"),
                    "first_APP": truth & first & (intent == "manipulated"),
                    "first_ATO": truth & first & (intent == "genuine"),
                    "lawful": ~truth,
                    "first_lawful": ~truth & first,
                    "new_recipient_lawful": ~truth & new,
                }
                item["nominal_slices"] = {
                    label: {"total": int(mask.sum()), "alerts": int((mask & pred).sum())}
                    for label, mask in masks.items()
                }
            result["candidates"][name] = item
    result.update(
        scope="Descriptive development only; private intent used solely after fitting. Bootstrap by fraud-containing case within each group; no multiplicity correction or final claim.",
        supervision_sha256=digest(output / "supervision-summary.json"),
        selection_sha256=digest(output / "selection.json"),
        sensitivity_sha256=digest(output / "sensitivity.json"),
        fit_attempts_consumed=supervision["fit_attempts_consumed"],
        inner_classifier_attempt_upper_bound=supervision["inner_classifier_attempt_upper_bound"],
    )
    write_json(output / "independent-verification.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", type=Path, required=True)
    result = summarize(parser.parse_args().run)
    print(json.dumps({"exact_group_checks": result["exact_group_checks"], "candidates": list(result["candidates"])}))
