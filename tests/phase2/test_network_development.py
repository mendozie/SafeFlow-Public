from scripts.phase2 import network_development as runner


def test_comparison_is_exactly_three_paired_estimators_with_identical_settings():
    configs = runner.candidate_configs()
    assert len(configs) == 6
    assert [c["feature_version"] for c in configs] == ["features.v3"] * 3 + ["features.v4"] * 3
    for left, right in zip(configs[:3], configs[3:], strict=True):
        assert left["parameters"] == right["parameters"]
        assert left["estimator"] == right["estimator"]
        assert len(left["feature_names"]) == 33
        assert len(right["feature_names"]) == 43
    forest, small, regularized = configs[:3]
    assert forest["estimator"] == "random_forest"
    assert {key: forest["parameters"][key] for key in ("n_estimators", "max_depth", "min_samples_leaf", "n_jobs")} == {
        "n_estimators": 100,
        "max_depth": 8,
        "min_samples_leaf": 5,
        "n_jobs": 1,
    }
    assert (small["parameters"]["max_leaf_nodes"], small["parameters"]["l2_regularization"]) == (15, 1)
    assert (regularized["parameters"]["max_leaf_nodes"], regularized["parameters"]["l2_regularization"]) == (31, 10)
    for config in configs:
        assert config["parameters"]["random_state"] == 42
        assert config["parameters"]["class_weight"] is None
        if config["estimator"] == "hgb":
            assert config["parameters"]["max_iter"] == 250
            assert config["parameters"]["learning_rate"] == 0.05
            assert config["parameters"]["early_stopping"] is False


def test_all_six_audits_follow_saved_validation_selection_and_reload_in_new_process(tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta
    from uuid import UUID

    import numpy as np
    from sklearn.pipeline import Pipeline

    from safeflow.contracts import Money, ObservedEvent, Truth

    labels = [False] * 40 + [True] * 40
    parts = {}
    for version, names in runner.FEATURE_SETS.items():
        matrix = np.zeros((80, len(names)))
        matrix[40:, 0] = 100
        parts[version] = {
            part: {
                "x": matrix.copy(),
                "labels": labels if part != "test" else [not v for v in labels],
                "event_ids": [str(UUID(int=(1000 if part == "test" else 2000) + i)) for i in range(80)],
                "omitted_missing_labels": [],
            }
            for part in ("train", "validation", "test")
        }
    events, truth = {}, {}
    for i, eid in enumerate(parts["features.v3"]["test"]["event_ids"]):
        events[eid] = ObservedEvent(
            stream_id=UUID(int=1),
            event_id=eid,
            event_seq=i + 1,
            occurred_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=i),
            source_account_id=UUID(int=2),
            target_account_id=UUID(int=3),
            money=Money(amount_minor="10000"),
        )
        fraud = not labels[i]
        truth[eid] = Truth(
            event_id=eid,
            is_fraud=fraud,
            observed_label=fraud,
            scenario="ato" if fraud else "legitimate",
            episode_id=UUID(int=900) if fraud else None,
        )
    output = tmp_path / "comparison"
    original_fit = Pipeline.fit

    def checked_fit(model, x, y, **kwargs):
        assert (output / "frozen.json").is_file()
        assert y == labels
        return original_fit(model, x, y, **kwargs)

    def audit_context(base):
        assert (output / "selection.json").is_file()
        return events, truth

    monkeypatch.setattr(runner, "load_development", lambda base: (parts, []))
    monkeypatch.setattr(runner, "load_audit_context", audit_context)
    monkeypatch.setattr(Pipeline, "fit", checked_fit)
    result = runner.run(output)
    assert len(result["development_audits"]) == 6
    assert result["selected_candidate"] == result["candidates"][0]["candidate_id"]
    assert result["reload_verification"]["fresh_process"] is True
    assert len(result["reload_verification"]["candidates"]) == 6
    for audit in result["development_audits"]:
        assert audit["metrics"]["recall"] == 0.0
        assert audit["metrics"]["false_positive_rate"] == 1.0
        assert audit["supplemental"]["false_alerts_per_1000_legitimate"] == 1000.0
