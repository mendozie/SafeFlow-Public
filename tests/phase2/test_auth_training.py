import numpy as np
import pytest

from safeflow.auth_features import AUTH_FEATURE_NAMES
from scripts.phase2.auth_training import AuthColumns


def test_network_only_uses_the_43_frozen_network_fields_from_full_auth_input():
    matrix = np.arange(61, dtype=float).reshape(1, 61)
    transform = AuthColumns("networkonly").fit(matrix)
    np.testing.assert_array_equal(transform.transform(matrix), np.arange(43, dtype=float).reshape(1, 43))
    full = AuthColumns("fullauth").fit(matrix)
    np.testing.assert_array_equal(full.transform(matrix), matrix)


@pytest.mark.parametrize("representation", ["fullauth", "networkonly"])
def test_auth_pipeline_roundtrips_full_input_schema_with_train_only_availability(tmp_path, representation):
    import json
    import subprocess
    import sys

    from safeflow.experiment import write_json
    from scripts.phase2.auth_training import ROOT, build_pipeline, save_candidate, verify_candidate

    x = np.zeros((20, 61))
    x[:, 0] = [0, 1] * 10
    x[:, -1] = np.nan
    model = build_pipeline("rf", representation).fit(x, [0, 1] * 10)
    assert len(model.named_steps["observed_columns"].retained_indices_) == (60 if representation == "fullauth" else 43)
    heldout = x[:2].copy()
    heldout[:, -1] = 77
    scores = model.predict_proba(heldout)[:, 1]
    directory = tmp_path / "candidates" / "tiny"
    artifact = save_candidate(
        directory,
        model,
        {"candidate_id": "tiny", "estimator": "rf", "representation": representation},
        {"feasible": False, "threshold": 1.1},
        AUTH_FEATURE_NAMES,
        heldout,
        scores,
    )
    assert verify_candidate(directory, artifact["manifest_sha256"])["max_abs_error"] == 0.0
    write_json(tmp_path / "candidates.json", [{"artifact": artifact}])
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase2.auth_training", "--verify", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout)["verified"] is True
    (directory / "pipeline.joblib").write_bytes(b"invalid-pickle")
    with pytest.raises(ValueError, match="pipeline checksum mismatch"):
        verify_candidate(directory, artifact["manifest_sha256"])


def test_paired_recall_difference_keeps_cases_together():
    from scripts.phase2.auth_training import paired_recall_uncertainty

    result = paired_recall_uncertainty(["a", "a", "b", "b"], [1, 1, 1, 1], [True] * 4, [False] * 4)
    assert result["difference"] == 1.0
    assert result["interval"] == [1.0, 1.0]
    assert result["clusters"] == 2


def test_no_validation_candidate_keeps_final_worlds_unopened(tmp_path):
    from safeflow.experiment import write_json
    from scripts.phase2.auth_training import audit_selected_final

    write_json(tmp_path / "selection.json", {"selected": {"capability": None, "access_overlap": None}})
    result = audit_selected_final(tmp_path, [{"path": "never-generated"}])
    assert result == {"status": "skipped_no_validation_candidate", "quality_gate": False, "final_worlds_scored": 0}


def test_h3_candidate_grid_is_exactly_eight_and_pools_training_prevalences():
    from scripts.phase2.auth_training import candidate_configs

    configs = candidate_configs()
    assert len(configs) == 8
    assert len({config["candidate_id"] for config in configs}) == 8
    assert all("training_prevalence" not in config for config in configs)
    assert {config["representation"] for config in configs} == {"fullauth", "networkonly"}


def test_paired_bootstrap_preserves_cases_without_the_target_scenario():
    from scripts.phase2.auth_training import paired_recall_uncertainty

    result = paired_recall_uncertainty(["ato", "app", "legit"], [1, 0, 0], [True, True, False], [False] * 3)
    assert result["clusters"] == 3
    assert 0 < result["valid_repeats"] < 500
    assert result["difference"] == 1.0


def test_development_pairs_cover_both_conditions_estimators_and_six_groups(tmp_path):
    from safeflow.experiment import write_json, write_jsonl
    from scripts.phase2.auth_training import candidate_configs, development_pair_diagnostics

    records = []
    for condition in ("capability", "access_overlap"):
        for rate in ("0.01", "0.05"):
            for seed in (83001, 83002, 83003):
                path = f"{condition}-{rate}-{seed}"
                folder = tmp_path / path
                folder.mkdir()
                write_json(folder / "schema.json", {"feature_names": list(AUTH_FEATURE_NAMES)})
                np.savez(
                    folder / "matrix.npz",
                    X=np.zeros((3, 61)),
                    is_fraud=[0, 1, 1],
                    observed_labels=[0, 1, 1],
                    event_ids=["normal", "ato", "app"],
                    case_ids=["normal-case", "ato-case", "app-case"],
                    part=["test"] * 3,
                )
                write_jsonl(
                    folder / "truth.jsonl",
                    [
                        {"event_id": eid, "scenario": scenario}
                        for eid, scenario in [("normal", "legitimate"), ("ato", "ato"), ("app", "social_engineering")]
                    ],
                )
                records.append({"path": path, "condition": condition, "seed": seed, "prevalence": rate})
    candidates = candidate_configs()
    audits = []
    for candidate in candidates:
        filename = candidate["candidate_id"] + ".jsonl"
        predictions = [
            {
                "event_id": eid,
                "group": f"{record['prevalence']}:{record['seed']}",
                "flagged": eid == ("ato" if candidate["representation"] == "fullauth" else "app"),
            }
            for record in records
            if record["condition"] == candidate["condition"]
            for eid in ("normal", "ato", "app")
        ]
        write_jsonl(tmp_path / filename, predictions)
        audits.append({"candidate_id": candidate["candidate_id"], "predictions_path": filename})
    results = development_pair_diagnostics(tmp_path, records, candidates, audits)
    assert set(results) == {"capability", "access_overlap"}
    for condition in results.values():
        assert set(condition) == {"hgb", "rf"}
        for pair in condition.values():
            assert len(pair["by_group"]) == 6
            for group in pair["by_group"].values():
                assert group["overall"]["difference"] == 0.0
                assert group["ato"]["difference"] == 1.0
                assert group["social_engineering"]["difference"] == -1.0
                assert group["ato"]["clusters"] == 3
    # An infeasible operating point produces no flags; attribution must still
    # be present when neither condition has a selected candidate.
    import json

    frozen = {"selected": {"capability": None, "access_overlap": None}}
    write_json(tmp_path / "selection.json", frozen)
    for audit in audits:
        path = tmp_path / audit["predictions_path"]
        rows = [dict(json.loads(line), flagged=False) for line in path.read_text().splitlines()]
        write_jsonl(path, rows)
    no_flags = development_pair_diagnostics(tmp_path, records, candidates, audits)
    assert json.loads((tmp_path / "selection.json").read_text()) == frozen
    for condition in no_flags.values():
        for pair in condition.values():
            assert len(pair["by_group"]) == 6
            for group in pair["by_group"].values():
                assert all(metric["difference"] == 0.0 for metric in group.values())


def test_auth_method_audit_keeps_lawful_recovery_errors_visible():
    from scripts.phase2.auth_training import auth_method_metrics

    labels = [False, False, True, True]
    cases = ["lawful_recovery", "ordinary", "ato", "app"]
    routes = ["recovery", "session", "credential", "session"]
    traces = [{"case_id": case, "access_method": route} for case, route in zip(cases, routes, strict=True)]
    decisions = [{"score": 0.9 if flag else 0.1, "flagged": flag} for flag in [True, False, True, False]]
    result = auth_method_metrics(labels, decisions, cases, traces)
    assert result["lawful_recovery"]["confusion_matrix"] == [[0, 1], [0, 0]]
    assert result["by_auth_method"]["credential"]["confusion_matrix"] == [[0, 0], [0, 1]]
    assert result["by_auth_method"]["session"]["confusion_matrix"] == [[1, 0], [1, 0]]


def test_real_auth_fixture_fits_and_audits_without_private_capabilities(tmp_path):
    from safeflow.auth_features import AUTH_FEATURE_VERSION
    from safeflow.auth_generator import AuthGeneratorConfig, generate_auth
    from safeflow.order_ablation import full_interval_split
    from scripts.phase2.auth_datasets import save_dataset
    from scripts.phase2.auth_training import audit_candidate, fit_validation
    from scripts.phase2.order_development import case_uncertainty

    config = AuthGeneratorConfig(n=600, clients=30, seed=42, fraud_ratio="0.20", duration_days=2)
    dataset = generate_auth(config)
    record = save_dataset(tmp_path, "tiny-auth", "capability", config, dataset, full_interval_split(dataset))
    candidate = fit_validation(
        tmp_path,
        {
            "candidate_id": "tiny-rf",
            "condition": "capability",
            "representation": "fullauth",
            "feature_version": AUTH_FEATURE_VERSION,
            "estimator": "rf",
        },
        [record],
    )
    audit = audit_candidate(tmp_path, candidate, [record], case_uncertainty)
    group = audit["by_group"]["0.20:42"]
    assert group["metrics"]["rows"] == record["part_counts"]["test"]
    assert group["uncertainty"]["repeats"] == 500
    assert set(group["by_auth_method"]) == {"session", "credential", "recovery"}
    assert sum(row["rows"] for row in group["by_auth_method"].values()) == group["metrics"]["rows"]
    assert group["lawful_recovery"]["fraud_rows"] == 0
    assert (
        group["first_seen_recipient"]["rows"] + group["previously_seen_recipient"]["rows"] == group["metrics"]["rows"]
    )
