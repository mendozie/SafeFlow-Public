"""Frozen observation sensitivity and descriptive case-paired recall intervals."""

import argparse
import gc
import json
from pathlib import Path

import joblib
import numpy as np

from safeflow.experiment import digest, write_json


def verified_manifest(directory, pinned_sha):
    """Reject changed manifests, models or score evidence before inference."""
    directory = Path(directory)
    if digest(directory / "manifest.json") != pinned_sha:
        raise ValueError("candidate manifest differs from frozen selection")
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    for filename, field in (("pipeline.joblib", "pipeline_sha256"), ("validation-controls.npz", "controls_sha256")):
        if digest(directory / filename) != manifest[field]:
            raise ValueError(f"candidate evidence changed: {filename}")
    return manifest


def frozen_flags(choice, scores):
    """Null/infeasible operating points never create alerts."""
    if not choice["feasible"]:
        return np.zeros(len(scores), dtype=bool)
    threshold = choice["threshold"]
    if not isinstance(threshold, (int, float)) or isinstance(threshold, bool) or not np.isfinite(threshold):
        raise ValueError("feasible threshold must be finite")
    return np.asarray(scores) >= threshold


def paired_case_recall(truth, case_ids, baseline_flags, candidate_flags, *, replicates, seed):
    """Bootstrap fraud-containing cases, preserving event dependence within a case."""
    arrays = [np.asarray(value) for value in (truth, case_ids, baseline_flags, candidate_flags)]
    if any(value.ndim != 1 for value in arrays) or len({len(value) for value in arrays}) != 1:
        raise ValueError("aligned vectors required")
    truth, cases, baseline, candidate = arrays
    if (
        not len(truth)
        or not np.isin(truth, (0, 1)).all()
        or not np.any(truth)
        or not np.isin(baseline, (0, 1)).all()
        or not np.isin(candidate, (0, 1)).all()
        or any(not isinstance(case, str) or not case for case in cases.tolist())
        or type(replicates) is not int
        or replicates < 2
        or type(seed) is not int
        or seed < 0
    ):
        raise ValueError("binary outcomes, nonempty cases and valid bootstrap parameters required")
    mask = truth.astype(bool)
    names, indices = np.unique(cases[mask], return_inverse=True)
    total = np.bincount(indices).astype(float)
    differences = np.bincount(indices, weights=candidate[mask].astype(float) - baseline[mask].astype(float))
    rng = np.random.default_rng(seed)
    estimates = []
    for _ in range(replicates):
        sample = rng.integers(0, len(names), size=len(names))
        estimates.append(float(differences[sample].sum() / total[sample].sum()))
    return {
        "unit": "fraud-containing case within group",
        "fraud_cases": len(names),
        "fraud_events": int(total.sum()),
        "replicates": replicates,
        "seed": seed,
        "recall_difference": float(differences.sum() / total.sum()),
        "percentile_95": np.quantile(estimates, [0.025, 0.975]).tolist(),
        "limitation": "descriptive development interval; does not remove adaptive model-selection bias",
    }


def run_sensitivity(output):
    """Evaluate every registered cell without fitting or changing any threshold."""
    from scripts.phase4.lab_quality_cycle5 import read_json
    from scripts.phase4.lab_quality_cycle5_fit import REQUIRED_STRESS, _evaluate
    from scripts.phase4.lab_quality_cycle13 import PROTOCOL, load_public_inputs, verify_preparation
    from scripts.phase4.lab_quality_instruction import make_instruction_world, project_instruction_observations

    output = Path(output).resolve()
    registered, _ = verify_preparation(output)
    protocol = read_json(PROTOCOL)
    selection = read_json(output / "selection.json")
    directory = output / "sensitivity"
    directory.mkdir(exist_ok=False)
    cells = protocol["sensitivity"]["cells"]
    if len({cell["name"] for cell in cells}) != len(cells):
        raise ValueError("sensitivity cells must have unique identities")
    models, manifests = {}, {}
    for entry in protocol["candidates"]:
        name = entry["name"]
        candidate = output / "candidates" / name
        pinned = selection["candidates"][name]
        manifest = verified_manifest(candidate, pinned["manifest_sha256"])
        resource_path = output / f"resources-fit-{name}.json"
        if (
            digest(resource_path) != pinned["resource_report_sha256"]
            or read_json(resource_path)["status"] != "succeeded"
        ):
            raise ValueError("candidate fit resource stage did not succeed")
        models[name], manifests[name] = joblib.load(candidate / "pipeline.joblib"), manifest
    worlds = ["nominal", *REQUIRED_STRESS]
    evaluations = {cell["name"]: {} for cell in cells}
    evidence = []
    case_intervals = {}
    baseline_dir = Path(registered["cycle8_path"]) / "candidates/heads_85_xgb"
    baseline = read_json(baseline_dir / "manifest.json")
    if digest(baseline_dir / "validation-controls.npz") != baseline["controls_sha256"]:
        raise ValueError("paired baseline saved controls changed")
    primary = protocol["primary_candidate"]
    primary_dir = output / "candidates" / primary
    nominal_saved = np.load(primary_dir / "validation-controls.npz", allow_pickle=False)
    baseline_saved = np.load(baseline_dir / "validation-controls.npz", allow_pickle=False)
    try:
        for world in worlds:
            root = Path(registered["cycle7_path"]) / "worlds" / world
            rows = read_json(root / "datasets.json")
            chunks = {cell["name"]: {name: [] for name in models} for cell in cells}
            identities = {field: [] for field in ("labels", "truth", "groups", "event_ids", "case_ids")}
            for row in rows:
                loaded = load_public_inputs(
                    Path(registered["cycle7_path"]), Path(registered["cycle5_path"]), world, row
                )
                with np.load(loaded["source85"], allow_pickle=False) as saved:
                    mask = saved["part"] == ("stress" if world == "single_use_recipients" else "validation")
                    base_x = saved["X"][mask]
                    for field, source in (
                        ("labels", "observed_labels"),
                        ("truth", "is_fraud"),
                        ("event_ids", "event_ids"),
                        ("case_ids", "case_ids"),
                    ):
                        identities[field].append(saved[source][mask])
                    identities["groups"].append(np.repeat(row["dataset_id"], int(mask.sum())))
                for cell in cells:
                    parameters = {**protocol["instruction_world"], **cell["overrides"]}
                    journal, audit = make_instruction_world(
                        loaded["events"],
                        loaded["case_ids"],
                        loaded["plans"],
                        loaded["world"],
                        **parameters,
                    )
                    appended = project_instruction_observations(loaded["events"], journal)[mask]
                    matrix = np.concatenate((base_x, appended), axis=1)
                    for name, model in models.items():
                        scores = np.asarray(model.predict_proba(matrix)[:, 1], dtype=float)
                        if not np.isfinite(scores).all() or ((scores < 0) | (scores > 1)).any():
                            raise ValueError("invalid sensitivity scores")
                        chunks[cell["name"]][name].append(scores)
                    # Inputs and deterministic mechanism are frozen; retain a reconstruction checksum.
                    import hashlib

                    journal_sha = hashlib.sha256(
                        json.dumps(journal, sort_keys=True, separators=(",", ":")).encode()
                    ).hexdigest()
                    evidence.append(
                        {
                            "cell": cell["name"],
                            "world": world,
                            "dataset_id": row["dataset_id"],
                            "public_journal_sha256": journal_sha,
                            "rows": int(mask.sum()),
                            "source85_sha256": row["matrix_sha256"],
                        }
                    )
                    del journal, audit, appended, matrix
                del loaded, base_x
                gc.collect()
            common = {field: np.concatenate(parts) for field, parts in identities.items()}
            for cell in cells:
                bundle = dict(common)
                world_evaluation = {}
                for name in models:
                    scores = np.concatenate(chunks[cell["name"]][name])
                    bundle[name + "_scores"] = scores
                    world_evaluation[name] = _evaluate(manifests[name]["selection"], {**common, "scores": scores})
                saved_path = directory / f"{cell['name']}--{world}.npz"
                np.savez_compressed(saved_path, **bundle)
                evaluations[cell["name"]][world] = {"candidates": world_evaluation, "scores_sha256": digest(saved_path)}
            for field in ("labels", "truth", "groups", "event_ids", "case_ids"):
                if not np.array_equal(common[field], baseline_saved[f"{world}_{field}"]) or not np.array_equal(
                    common[field], nominal_saved[f"{world}_{field}"]
                ):
                    raise ValueError("sensitivity/candidate/baseline row identities differ")
            base_choice = baseline["selection"]
            primary_choice = manifests[primary]["selection"]
            base_flags = frozen_flags(base_choice, baseline_saved[f"{world}_scores"])
            primary_flags = frozen_flags(primary_choice, nominal_saved[f"{world}_scores"])
            params = protocol["sensitivity"]["paired_bootstrap"]
            case_intervals[world] = {}
            for group in np.unique(common["groups"]):
                mask = common["groups"] == group
                case_intervals[world][str(group)] = paired_case_recall(
                    common["truth"][mask],
                    common["case_ids"][mask],
                    base_flags[mask],
                    primary_flags[mask],
                    replicates=params["replicates"],
                    seed=params["seed"],
                )
            write_json(directory / "progress.json", {"worlds_finished": list(case_intervals), "last_world": world})
            print(json.dumps({"sensitivity_world": world, "cells": len(cells), "status": "complete"}), flush=True)
            del chunks, common
            gc.collect()
    finally:
        nominal_saved.close()
        baseline_saved.close()
    passed_cells = []
    for cell in cells:
        if all(evaluations[cell["name"]][world]["candidates"][primary]["all_groups_passed"] for world in worlds):
            passed_cells.append(cell["name"])
    working = [cell["name"] for cell in cells if cell["role"] == "working"]
    result = {
        "status": "complete",
        "protocol_sha256": digest(PROTOCOL),
        "primary_candidate": primary,
        "working_cells": working,
        "passed_cells": passed_cells,
        "all_working_cells_passed": all(name in passed_cells for name in working),
        "final_gate_passed": selection["selected"] == primary and all(name in passed_cells for name in working),
        "evaluations": evaluations,
        "paired_case_intervals": case_intervals,
        "projection_evidence": evidence,
        "thresholds_unchanged": True,
        "bank_activation_allowed": False,
    }
    write_json(output / "sensitivity.json", result)
    return {
        key: value
        for key, value in result.items()
        if key not in ("evaluations", "paired_case_intervals", "projection_evidence")
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(run_sensitivity(args.run)))


if __name__ == "__main__":
    main()
