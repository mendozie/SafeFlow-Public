import numpy as np

from safeflow.observation_projection import OBSERVATION_FEATURE_NAMES
from scripts.phase2.recipient_training import RecipientColumns


def test_network_ablation_removes_ten_network_columns_only():
    matrix = np.arange(51, dtype=float).reshape(1, 51)
    transform = RecipientColumns("networkablated").fit(matrix)
    result = transform.transform(matrix)
    assert result.shape == (1, 41)
    assert OBSERVATION_FEATURE_NAMES.index("recipient_incoming_count_1d") not in result[0]
    assert OBSERVATION_FEATURE_NAMES.index("device_changed") in result[0]


def test_network_ablation_pipeline_roundtrips_full_input_schema(tmp_path):
    import json
    import subprocess
    import sys

    from safeflow.experiment import write_json
    from scripts.phase2.recipient_training import ROOT, build_pipeline, save_candidate, verify_candidate

    x = np.zeros((20, 51))
    x[:, 0] = [0, 1] * 10
    x[:, -1] = np.nan
    model = build_pipeline("rf", "networkablated").fit(x, [0, 1] * 10)
    heldout = x[:2].copy()
    heldout[:, -1] = 77
    scores = model.predict_proba(heldout)[:, 1]
    directory = tmp_path / "candidates" / "tiny"
    artifact = save_candidate(
        directory,
        model,
        {"candidate_id": "tiny", "estimator": "rf", "representation": "networkablated"},
        {"feasible": False, "threshold": 1.1},
        OBSERVATION_FEATURE_NAMES,
        heldout,
        scores,
    )
    assert verify_candidate(directory, artifact["manifest_sha256"])["max_abs_error"] == 0.0
    write_json(tmp_path / "candidates.json", [{"artifact": artifact}])
    process = subprocess.run(
        [sys.executable, "-m", "scripts.phase2.recipient_training", "--verify", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout)["verified"] is True
    import pytest

    (directory / "pipeline.joblib").write_bytes(b"invalid-pickle")
    with pytest.raises(ValueError, match="pipeline checksum mismatch"):
        verify_candidate(directory, artifact["manifest_sha256"])


def test_paired_recall_difference_keeps_cases_together():
    from scripts.phase2.recipient_training import paired_recall_uncertainty

    result = paired_recall_uncertainty(["a", "a", "b", "b"], [1, 1, 1, 1], [True] * 4, [False] * 4)
    assert result["difference"] == 1.0
    assert result["interval"] == [1.0, 1.0]
    assert result["clusters"] == 2


def test_no_validation_candidate_keeps_final_worlds_unopened(tmp_path):
    from safeflow.experiment import write_json
    from scripts.phase2.recipient_training import audit_selected_final

    write_json(tmp_path / "selection.json", {"selected": {"mechanistic": None, "matched_overlap": None}})
    result = audit_selected_final(tmp_path, [{"path": "never-generated"}])
    assert result == {"status": "skipped_no_validation_candidate", "quality_gate": False, "final_worlds_scored": 0}


def test_h2_candidate_grid_is_exactly_eight_and_pools_training_prevalences():
    from scripts.phase2.recipient_training import candidate_configs

    configs = candidate_configs()
    assert len(configs) == 8
    assert len({config["candidate_id"] for config in configs}) == 8
    assert all("training_prevalence" not in config for config in configs)
    assert {config["representation"] for config in configs} == {"fullv5", "networkablated"}


def test_paired_bootstrap_preserves_cases_without_the_target_scenario():
    from scripts.phase2.recipient_training import paired_recall_uncertainty

    result = paired_recall_uncertainty(["ato", "app", "legit"], [1, 0, 0], [True, True, False], [False] * 3)
    assert result["clusters"] == 3
    assert 0 < result["valid_repeats"] < 500
    assert result["difference"] == 1.0


def test_real_recipient_fixture_fits_and_audits_without_private_features(tmp_path):
    from safeflow.order_ablation import full_interval_split
    from safeflow.recipient_generator import RecipientGeneratorConfig, generate_recipients
    from scripts.phase2.order_development import case_uncertainty
    from scripts.phase2.recipient_datasets import save_dataset
    from scripts.phase2.recipient_training import audit_candidate, fit_validation

    config = RecipientGeneratorConfig(n=600, clients=30, seed=42, fraud_ratio="0.20", duration_days=2)
    dataset = generate_recipients(config)
    record = save_dataset(tmp_path, "tiny", "mechanistic", config, dataset, full_interval_split(dataset))
    candidate = fit_validation(
        tmp_path,
        {
            "candidate_id": "tiny-rf",
            "condition": "mechanistic",
            "representation": "networkablated",
            "feature_version": "features.v5",
            "estimator": "rf",
        },
        [record],
    )
    audit = audit_candidate(tmp_path, candidate, [record], case_uncertainty)
    metrics = audit["by_group"]["0.20:42"]
    assert metrics["metrics"]["rows"] == record["part_counts"]["test"]
    assert metrics["uncertainty"]["repeats"] == 500
    assert "merchant" in metrics["by_recipient_mechanism"]
    assert metrics["lawful_analogues"]["merchant"]["fraud_rows"] == 0
    assert (
        metrics["first_seen_recipient"]["rows"] + metrics["previously_seen_recipient"]["rows"]
        == metrics["metrics"]["rows"]
    )


def test_development_pairs_cover_both_conditions_estimators_and_six_groups(tmp_path):
    from safeflow.experiment import write_json, write_jsonl
    from scripts.phase2.recipient_training import candidate_configs, development_pair_diagnostics

    records = []
    for condition in ("mechanistic", "matched_overlap"):
        for rate in ("0.01", "0.05"):
            for seed in (82001, 82002, 82003):
                path = f"{condition}-{rate}-{seed}"
                folder = tmp_path / path
                folder.mkdir()
                write_json(folder / "schema.json", {"feature_names": list(OBSERVATION_FEATURE_NAMES)})
                np.savez(
                    folder / "matrix.npz",
                    X=np.zeros((3, 51)),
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
                "flagged": eid == ("ato" if candidate["representation"] == "fullv5" else "app"),
            }
            for record in records
            if record["condition"] == candidate["condition"]
            for eid in ("normal", "ato", "app")
        ]
        write_jsonl(tmp_path / filename, predictions)
        audits.append({"candidate_id": candidate["candidate_id"], "predictions_path": filename})
    results = development_pair_diagnostics(tmp_path, records, candidates, audits)
    assert set(results) == {"mechanistic", "matched_overlap"}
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

    frozen = {"selected": {"mechanistic": None, "matched_overlap": None}}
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
