"""Read saved cycle14 scores only; no fitting, inference or threshold search.

Run with the frozen research environment from the repository root:
  python -m scripts.phase4.reassess_cycle14 --output .local/reassessment.json
Imported by the reassessment driver; it does not write or change model artifacts.
"""

import hashlib
import json
from pathlib import Path

import numpy as np


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def audit(repo):
    run = repo / ".local/phase4/lab-quality/cycle14-20260929"
    candidate = "robust_weights_xgb"
    world = "delayed_noisy_reports"
    group = "dev-capability-p0.01-seed83003"
    registration_path = run / "registration.json"
    registration = read(registration_path)
    parent = Path(registration["parent"])
    directory = run / "candidates" / candidate
    manifest_path = directory / "manifest.json"
    manifest = read(manifest_path)
    selection_path = run / "selection.json"
    reload_path = directory / "fresh-reload.json"
    assert sha(manifest_path) == read(selection_path)["candidates"][candidate]["manifest_sha256"]
    reload = read(reload_path)
    assert reload["verified"] is True and reload["manifest_sha256"] == sha(manifest_path)
    controls_path = directory / "validation-controls.npz"
    assert sha(controls_path) == manifest["controls_sha256"]
    index_path = parent / "worlds" / world / "datasets.json"
    row = next(r for r in read(index_path) if r["dataset_id"] == group)
    matrix_path = index_path.parent / row["matrix"]
    private_path = index_path.parent / row["audit"]
    assert sha(matrix_path) == row["matrix_sha256"]
    assert sha(private_path) == row["audit_sha256"]
    private = {r["case_id"]: r for r in read(private_path)["generation"]["private_cases"]}
    names = registration["feature_names"]
    assert len(names) == 97
    columns = [61, 62, 63, 64, *range(85, 94), 96]
    assert len(columns) == 14
    with np.load(controls_path, allow_pickle=False) as saved, np.load(matrix_path, allow_pickle=False) as matrix:
        mask = saved[world + "_groups"] == group
        nominal_mask = saved["nominal_groups"] == group
        for key in ("event_ids", "case_ids", "truth", "labels"):
            assert np.array_equal(saved[world + "_" + key][mask], saved["nominal_" + key][nominal_mask])
        ids, cases = saved[world + "_event_ids"][mask], saved[world + "_case_ids"][mask]
        truth_values = saved[world + "_truth"][mask]
        assert set(np.unique(truth_values)) <= {0, 1}
        truth = truth_values.astype(bool)
        scores = saved[world + "_scores"][mask]
        nominal_scores = saved["nominal_scores"][nominal_mask]
        assert np.isfinite(scores).all() and np.isfinite(nominal_scores).all()
        lookup = {eid: i for i, eid in enumerate(matrix["event_ids"])}
        positions = [lookup[eid] for eid in ids]
        assert np.array_equal(matrix["case_ids"][positions], cases)
        assert np.array_equal(matrix["is_fraud"][positions], truth_values)
        X = matrix["X"][positions]
        assert X.shape == (len(ids), 97)
        threshold = manifest["selection"]["threshold"]
        assert manifest["selection"]["feasible"]
        predictions, nominal_predictions = scores >= threshold, nominal_scores >= threshold
        missed, found, lawful = truth & ~predictions, truth & predictions, ~truth
        intent = np.array([private[c]["owner_intent"] for c in cases])
        cohorts = {"missed_fraud": missed, "found_fraud": found, "lawful": lawful}
        cohort_counts = {}
        for label, chosen in cohorts.items():
            cohort_counts[label] = {
                "events": int(chosen.sum()), "cases": len(set(cases[chosen])),
                "APP_events": int(sum(chosen & truth & (intent == "manipulated"))),
                "APP_cases": len(set(cases[chosen & truth & (intent == "manipulated")])),
                "ATO_events": int(sum(chosen & truth & (intent == "genuine"))),
                "ATO_cases": len(set(cases[chosen & truth & (intent == "genuine")])),
                "score_quantiles_0_25_50_75_100": np.quantile(scores[chosen], [0, .25, .5, .75, 1]).tolist(),
            }
        assert cohort_counts["missed_fraud"]["events"] == 37
        assert cohort_counts["missed_fraud"]["cases"] == 13
        assert cohort_counts["missed_fraud"]["APP_events"] == 33
        assert cohort_counts["missed_fraud"]["ATO_events"] == 4
        signals = {}
        for name in ("confirmation_verified", "receiver_direct_reports", "receiver_linked_reports",
                     "instruction_verified", "instruction_signature_invalid", "instruction_beneficiary_mismatch",
                     "instruction_unknown_source", "instruction_service_unavailable", "instruction_missing",
                     "instruction_reported_external_contact", "instruction_response_missing"):
            values = X[:, names.index(name)]
            signals[name] = {label: int(sum(chosen & (values > 0))) for label, chosen in cohorts.items()}
        assert signals["confirmation_verified"]["missed_fraud"] == 36
        assert signals["instruction_signature_invalid"]["missed_fraud"] == 21
        assert signals["instruction_signature_invalid"]["lawful"] == 198
        categorical = X[:, columns]
        assert np.isfinite(categorical).all() and set(np.unique(categorical)) <= {0, 1}
        matches = np.all(categorical[lawful, None, :] == categorical[None, missed, :], axis=2)
        counts = matches.sum(axis=0)
        exact97 = [bool(np.any(np.all(X[lawful] == event, axis=1))) for event in X[missed]]
        assert int(sum(counts > 0)) == 37 and sum(exact97) == 0
        assert (int(counts.min()), float(np.median(counts)), int(counts.max())) == (8, 45., 1091)
        confusion = {"TP": int(sum(found)), "FP": int(sum(lawful & predictions)),
                     "FN": int(sum(missed)), "TN": int(sum(lawful & ~predictions))}
        assert confusion == {"TP": 23, "FP": 15, "FN": 37, "TN": 5910}
        nominal = {"TP": int(sum(truth & nominal_predictions)), "FP": int(sum(lawful & nominal_predictions)),
                   "lost_fraud_after_report_stress": int(sum(truth & nominal_predictions & ~predictions)),
                   "gained_fraud_after_report_stress": int(sum(truth & ~nominal_predictions & predictions))}
        assert nominal == {"TP": 42, "FP": 15, "lost_fraud_after_report_stress": 19, "gained_fraud_after_report_stress": 0}
        result = {
            "candidate": candidate, "world": world, "group": group,
            "fixed_threshold": threshold, "confusion": confusion, "cohorts": cohort_counts,
            "positive_public_signals": signals, "nominal_pairing": nominal,
            "observed_label_truth_mismatches": int(sum(saved[world + "_labels"][mask] != truth_values)),
            "categorical_analogs": {
                "definition": "Exact equality of all 14 binary features, missed fraud versus lawful validation events in the same dataset and world; no matching on continuous history or outcome.",
                "zero_based_columns": [{"index": i, "name": names[i]} for i in columns],
                "missed_events_with_lawful_analog": int(sum(counts > 0)),
                "distinct_missed_patterns": len(np.unique(categorical[missed], axis=0)),
                "lawful_analog_count_min_median_max": [int(counts.min()), float(np.median(counts)), int(counts.max())],
                "union_lawful_analog_events": int(sum(matches.any(axis=1))),
                "missed_events_with_exact_all97_lawful_match": sum(exact97),
            },
            "score_overlap": {
                "lawful_at_or_above_lowest_missed_score": int(sum(scores[lawful] >= scores[missed].min())),
                "lawful_at_or_above_highest_missed_score": int(sum(scores[lawful] >= scores[missed].max())),
            },
            "limits": "Descriptive previously viewed development analysis. APP/ATO are private post-fit slices. Categorical analogs do not establish full observational equivalence or a Bayes error bound. No training, inference, threshold selection or new accepted decision rule. Full parent source closure is not re-executed by this script.",
        }
    artifacts = {"script": Path(__file__).resolve(), "registration": registration_path,
                 "selection": selection_path, "manifest": manifest_path, "fresh_reload": reload_path,
                 "controls": controls_path, "parent_world_index": index_path,
                 "parent_matrix": matrix_path, "parent_private_audit": private_path}
    result["artifacts"] = {key: {"path": path.resolve().relative_to(repo.resolve()).as_posix(), "sha256": sha(path)} for key, path in artifacts.items()}
    result["runtime"] = {"numpy": np.__version__}
    return result
