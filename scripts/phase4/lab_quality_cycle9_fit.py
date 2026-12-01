"""Fit and reload one explicitly paired public CatBoost ranker."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import joblib
import numpy as np
from catboost import CatBoostRanker, Pool

from safeflow.experiment import digest, write_json
from safeflow.research_selection import choose_grouped_operating_point
from scripts.phase2.access_development import ObservedTrainingColumns
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle5_fit import (
    DIAGNOSTIC_CONTROLS,
    REQUIRED_STRESS,
    _evaluate,
    _part,
    _versions,
)
from scripts.phase4.lab_quality_cycle9 import (
    raw_to_unit_scores,
    training_parts,
    verify_materialization,
)

CANDIDATE = "tail_pairlogit_85_catboost"


def freeze_fit(output):
    output = Path(output).resolve()
    cycle7, record, protocol, index = verify_materialization(output)
    prep_resource_path = output / "resources-prepare-tail-pairs.json"
    prep_resource = read_json(prep_resource_path)
    if (prep_resource["status"] != "succeeded"
            or prep_resource["stage"] != "prepare-tail-pairs"):
        raise ValueError("cycle9 pair preparation was not resource-supervised successfully")
    target = output / "fit-preregistration.json"
    if target.exists() or (output / "candidates" / CANDIDATE).exists():
        raise ValueError("cycle9 fit already registered or attempted")
    result = {
        "protocol_sha256": record["protocol_sha256"],
        "source_sha256": record["source_sha256"],
        "preparation_registration_sha256": digest(output / "preparation-registration.json"),
        "pair_index_sha256": digest(output / "pair-index.json"),
        "tail_pairs_sha256": index["tail_pairs_sha256"],
        "preparation_resource_sha256": digest(prep_resource_path),
        "fit_runner_sha256": digest(Path(__file__)),
        "versions": _versions(),
        "status": "registered_before_single_cycle9_fit",
    }
    write_json(target, result)
    return result


def verify_fit_freeze(output):
    output = Path(output).resolve()
    cycle7, record, protocol, index = verify_materialization(output)
    fit = read_json(output / "fit-preregistration.json")
    if (fit["protocol_sha256"] != record["protocol_sha256"]
            or fit["source_sha256"] != record["source_sha256"]
            or fit["preparation_registration_sha256"] != digest(
                output / "preparation-registration.json")
            or fit["pair_index_sha256"] != digest(output / "pair-index.json")
            or fit["tail_pairs_sha256"] != index["tail_pairs_sha256"]
            or fit["preparation_resource_sha256"] != digest(
                output / "resources-prepare-tail-pairs.json")
            or fit["fit_runner_sha256"] != digest(Path(__file__))
            or fit["versions"] != _versions()
            or fit["status"] != "registered_before_single_cycle9_fit"):
        raise ValueError("cycle9 fit source, pairs, prep resource or runtime changed")
    return cycle7, record, protocol, index, fit


def _score(bundle, cycle7, kind, *, transform=True):
    root = cycle7 / "worlds" / kind
    records = read_json(root / "datasets.json")
    part = "stress" if kind == "single_use_recipients" else "validation"
    matrix, labels, truth, groups, ids, cases = _part(root, records, part)
    raw = np.asarray(bundle["ranker"].predict(bundle["observed_columns"].transform(matrix)),
                     dtype=np.float64)
    if raw.shape != (len(matrix),):
        raise ValueError("cycle9 ranker requires one raw score per public event")
    result = {"raw_scores": raw, "labels": labels, "truth": truth,
              "groups": groups, "event_ids": ids, "case_ids": cases}
    if transform:
        result["scores"] = raw_to_unit_scores(raw)
    return result


def save_raw_controls_then_transform(directory, controls):
    """Preserve ranker evidence before a collision can reject score mapping."""
    np.savez_compressed(directory / "raw-controls.npz",
                        **{f"{kind}_{field}": values for kind, control in controls.items()
                           for field, values in control.items()})
    raw_to_unit_scores(np.concatenate([control["raw_scores"] for control in controls.values()]))
    for control in controls.values():
        control["scores"] = raw_to_unit_scores(control["raw_scores"])
    return controls


def fit_one(output):
    output = Path(output).resolve()
    cycle7, record, protocol, index, fit = verify_fit_freeze(output)
    directory = output / "candidates" / CANDIDATE
    if directory.exists():
        raise ValueError("cycle9 candidate already attempted")
    directory.mkdir(parents=True)
    write_json(directory / "state.json", {"status": "started", "candidate_id": CANDIDATE})
    matrix, labels, weights, worlds, datasets, event_ids = training_parts(cycle7, protocol)
    with np.load(output / "tail-pairs.npz", allow_pickle=False) as saved:
        if (not np.array_equal(saved["labels"], labels)
                or not np.array_equal(saved["weights"], weights)
                or not np.array_equal(saved["worlds"], worlds)
                or not np.array_equal(saved["datasets"], datasets)
                or not np.array_equal(saved["event_ids"], event_ids)):
            raise ValueError("cycle9 frozen pairs not aligned to parent train rows")
        order = saved["order"].copy()
        group_ids = saved["group_ids"].copy()
        pairs = saved["pairs"].copy()
        pairs_weight = saved["pairs_weight"].copy()
    columns = ObservedTrainingColumns().fit(matrix)
    transformed = columns.transform(matrix)
    pool = Pool(data=transformed[order], label=labels[order], group_id=group_ids,
                pairs=pairs, pairs_weight=pairs_weight)
    ranker = CatBoostRanker(**protocol["candidate"]["parameters"])
    ranker.fit(pool)
    bundle = {"observed_columns": columns, "ranker": ranker,
              "score_semantics": "fixed_sigmoid_of_raw_uncalibrated_ranking_score"}
    joblib.dump(bundle, directory / "ranker.joblib")
    controls = {kind: _score(bundle, cycle7, kind, transform=False)
                for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS)}
    # A collision must fail the attempt while preserving both the fitted ranker
    # and every raw score for diagnosis; no alternate mapping or retry follows.
    save_raw_controls_then_transform(directory, controls)
    nominal = controls["nominal"]
    choice = choose_grouped_operating_point(
        nominal["labels"].tolist(), nominal["scores"].tolist(),
        nominal["groups"].tolist(), max_fpr=0.005, min_precision=0.50,
    )
    evaluation = {kind: _evaluate(choice, value) for kind, value in controls.items()}
    eligible = (evaluation["nominal"]["all_groups_passed"]
                and all(evaluation[kind]["all_groups_passed"] for kind in REQUIRED_STRESS))
    np.savez_compressed(directory / "validation-controls.npz",
                        **{f"{kind}_{field}": values for kind, control in controls.items()
                           for field, values in control.items()})
    manifest = {
        "candidate_id": CANDIDATE,
        "paired_cycle7_baseline": "density_85_catboost",
        "paired_cycle7_manifest_sha256": digest(
            cycle7 / "candidates/density_85_catboost/manifest.json"),
        "parameters": protocol["candidate"]["parameters"],
        "score_semantics": bundle["score_semantics"],
        "feature_names": record["feature_names"],
        "selected_indices": columns.retained_indices_,
        "training_worlds": protocol["training_worlds"],
        "train_rows": len(matrix), "positive_train_versions": int((labels == 1).sum()),
        "pair_count": len(pairs), "pair_weight_sum": float(pairs_weight.sum()),
        "protocol_sha256": fit["protocol_sha256"],
        "source_sha256": fit["source_sha256"],
        "pair_index_sha256": fit["pair_index_sha256"],
        "tail_pairs_sha256": fit["tail_pairs_sha256"],
        "fit_runner_sha256": fit["fit_runner_sha256"],
        "ranker_sha256": digest(directory / "ranker.joblib"),
        "raw_controls_sha256": digest(directory / "raw-controls.npz"),
        "controls_sha256": digest(directory / "validation-controls.npz"),
        "selection": choice, "evaluation": evaluation,
        "globally_eligible": eligible, "versions": fit["versions"],
    }
    write_json(directory / "manifest.json", manifest)
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase4.lab_quality_cycle9_fit", "--verify",
         str(directory), digest(directory / "manifest.json")],
        cwd=ROOT, capture_output=True, text=True,
    )
    if process.returncode:
        raise RuntimeError(f"cycle9 ranker reload parity failed: {process.stderr}")
    write_json(directory / "reload.json", json.loads(process.stdout))
    write_json(directory / "state.json", {"status": "complete", "candidate_id": CANDIDATE})
    return {"candidate_id": CANDIDATE, "globally_eligible": eligible,
            "nominal_min_recall": choice["min_recall"],
            "manifest_sha256": digest(directory / "manifest.json")}


def verify_candidate(directory, expected_manifest_sha256):
    directory = Path(directory).resolve()
    if digest(directory / "manifest.json") != expected_manifest_sha256:
        raise ValueError("cycle9 candidate manifest changed")
    manifest = read_json(directory / "manifest.json")
    cycle7, record, protocol, index, fit = verify_fit_freeze(directory.parents[1])
    if (manifest["candidate_id"] != CANDIDATE
            or manifest["paired_cycle7_baseline"] != "density_85_catboost"
            or manifest["paired_cycle7_manifest_sha256"] != digest(
                cycle7 / "candidates/density_85_catboost/manifest.json")
            or manifest["parameters"] != protocol["candidate"]["parameters"]
            or manifest["score_semantics"] != "fixed_sigmoid_of_raw_uncalibrated_ranking_score"
            or manifest["feature_names"] != record["feature_names"]
            or manifest["training_worlds"] != protocol["training_worlds"]
            or manifest["train_rows"] != 539970
            or manifest["positive_train_versions"] != index["audit"]["observed_positive_versions"]
            or manifest["pair_count"] != index["audit"]["pairs"]
            or not np.isclose(manifest["pair_weight_sum"],
                              index["audit"]["positive_pair_weight_sum"])
            or manifest["protocol_sha256"] != fit["protocol_sha256"]
            or manifest["source_sha256"] != fit["source_sha256"]
            or manifest["pair_index_sha256"] != fit["pair_index_sha256"]
            or manifest["tail_pairs_sha256"] != fit["tail_pairs_sha256"]
            or manifest["fit_runner_sha256"] != digest(Path(__file__))
            or manifest["ranker_sha256"] != digest(directory / "ranker.joblib")
            or manifest["raw_controls_sha256"] != digest(directory / "raw-controls.npz")
            or manifest["controls_sha256"] != digest(directory / "validation-controls.npz")
            or manifest["versions"] != fit["versions"]):
        raise ValueError("cycle9 ranker provenance changed")
    bundle = joblib.load(directory / "ranker.joblib")
    if (not isinstance(bundle, dict)
            or not isinstance(bundle.get("observed_columns"), ObservedTrainingColumns)
            or not isinstance(bundle.get("ranker"), CatBoostRanker)
            or bundle.get("score_semantics") != manifest["score_semantics"]
            or bundle["observed_columns"].n_features_in_ != 85
            or bundle["observed_columns"].retained_indices_ != manifest["selected_indices"]):
        raise ValueError("cycle9 saved raw-ranker contract changed")
    parity = {}
    with (np.load(directory / "validation-controls.npz", allow_pickle=False) as saved,
          np.load(directory / "raw-controls.npz", allow_pickle=False) as raw_saved):
        for kind in ("nominal", *REQUIRED_STRESS, *DIAGNOSTIC_CONTROLS):
            actual = _score(bundle, cycle7, kind)
            if any(not np.array_equal(saved[f"{kind}_{field}"], values)
                   for field, values in actual.items()):
                raise ValueError(f"cycle9 {kind} raw/unit reload parity failed")
            if any(not np.array_equal(raw_saved[f"{kind}_{field}"], values)
                   for field, values in actual.items() if field != "scores"):
                raise ValueError(f"cycle9 {kind} raw diagnostic evidence changed")
            parity[kind] = {"rows": len(actual["scores"]), "max_abs_error": 0.0}
    return {"verified": True, "parity": parity}


def select_candidate(output):
    output = Path(output).resolve()
    _, _, _, _, fit = verify_fit_freeze(output)
    if (output / "selection.json").exists():
        raise ValueError("cycle9 selection already frozen")
    resource = read_json(output / f"resources-fit-{CANDIDATE}.json")
    if resource["stage"] != f"fit-{CANDIDATE}":
        raise ValueError("cycle9 fit resource report stage changed")
    directory = output / "candidates" / CANDIDATE
    complete = (directory / "state.json").exists() and read_json(directory / "state.json") == {
        "status": "complete", "candidate_id": CANDIDATE,
    }
    manifest = None
    if complete:
        verify_candidate(directory, digest(directory / "manifest.json"))
        manifest = read_json(directory / "manifest.json")
    winner = bool(complete and resource["status"] == "succeeded" and manifest["globally_eligible"])
    result = {
        "selected": CANDIDATE if winner else None,
        "threshold": manifest["selection"]["threshold"] if winner else None,
        "status": "development_gates_passed_final_still_closed" if winner else
                  "no_development_quality_and_operational_candidate_final_closed",
        "scientifically_eligible": bool(manifest and manifest["globally_eligible"]),
        "operationally_eligible": resource["status"] == "succeeded",
        "candidate_manifest_sha256": digest(directory / "manifest.json") if complete else None,
        "resource_report_sha256": digest(output / f"resources-fit-{CANDIDATE}.json"),
        "fit_preregistration_sha256": digest(output / "fit-preregistration.json"),
        "protocol_sha256": fit["protocol_sha256"],
    }
    write_json(output / "selection.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--verify-freeze", type=Path)
    parser.add_argument("--fit", type=Path)
    parser.add_argument("--verify", nargs=2, metavar=("CANDIDATE_DIR", "MANIFEST_SHA256"))
    parser.add_argument("--select", type=Path)
    args = parser.parse_args()
    if args.freeze:
        result = freeze_fit(args.freeze)
    elif args.verify_freeze:
        verify_fit_freeze(args.verify_freeze)
        result = {"verified": True}
    elif args.fit:
        result = fit_one(args.fit)
    elif args.verify:
        result = verify_candidate(Path(args.verify[0]), args.verify[1])
    elif args.select:
        result = select_candidate(args.select)
    else:
        parser.error("one stage required")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
