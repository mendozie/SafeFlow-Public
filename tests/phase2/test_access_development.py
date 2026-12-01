from datetime import UTC, datetime, timedelta

from scripts.phase2.access_development import as_float_matrix, case_temporal_split


def test_case_split_purges_legitimate_multi_payment_cases_across_time_boundary():
    events = [
        {
            "event_id": str(i),
            "event_seq": i + 1,
            "occurred_at": (datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=i)).isoformat(),
        }
        for i in range(20)
    ]
    truth = [
        {"event_id": str(i), "is_fraud": i % 2 == 0, "episode_id": str(i) if i % 2 == 0 else None} for i in range(20)
    ]
    cases = {str(i): str(i) for i in range(20)}
    cases["11"] = cases["13"] = "legitimate-crossing"
    split = case_temporal_split(events, truth, cases)
    assert {row["event_id"] for row in split["excluded"]} == {"11", "13"}
    assert "11" not in split["parts"]["train"]
    assert "13" not in split["parts"]["validation"]


def test_fixed_numeric_transform_preserves_column_order_and_missing_without_fitting():
    import numpy as np

    result = as_float_matrix([[None, 7.0, 0.0], [2.0, None, 1.0]])
    assert isinstance(result, np.ndarray)
    assert result.dtype == np.float64
    assert np.isnan(result[0, 0]) and np.isnan(result[1, 1])
    assert result[0, 1:].tolist() == [7.0, 0.0]
    assert result[1, [0, 2]].tolist() == [2.0, 1.0]


def test_pooled_cells_save_every_selection_before_audit_and_reload_missing_transform(tmp_path, monkeypatch):
    from uuid import UUID

    from sklearn.pipeline import Pipeline

    from safeflow.contracts import Money, ObservedEvent, Truth
    from scripts.phase2 import access_development as runner

    labels = [False] * 40 + [True] * 40
    events, truth, seeds, routes = {}, {}, {}, {}
    for i, value in enumerate(labels):
        eid = str(UUID(int=1000 + i))
        events[eid] = ObservedEvent(
            stream_id=UUID(int=1),
            event_id=eid,
            event_seq=i + 1,
            occurred_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=i),
            source_account_id=UUID(int=2),
            target_account_id=UUID(int=3),
            money=Money(amount_minor="10000"),
        )
        truth[eid] = Truth(
            event_id=eid,
            is_fraud=not value,
            observed_label=not value,
            scenario="ato" if not value else "legitimate",
            episode_id=UUID(int=900) if not value else None,
        )
        seeds[eid] = 81001 + i % 2
        routes[eid] = "existing_session" if i % 2 else "new_device"
    cells = {}
    for cell_id in ("illustrative-complete", "illustrative-none"):
        parts = {}
        for version, names in runner.FEATURE_SETS.items():
            matrix = [[100.0 if value else 0.0] + [0.0] * (len(names) - 1) for value in labels]
            if version == "features.v5":
                for row in matrix:
                    row[43] = None
            parts[version] = {
                part: {
                    "x": matrix,
                    "labels": labels if part != "test" else [not value for value in labels],
                    "event_ids": list(events) if part == "test" else [str(UUID(int=2000 + i)) for i in range(80)],
                    "omitted_missing_labels": [],
                }
                for part in ("train", "validation", "test")
            }
        cells[cell_id] = {
            "parts": parts,
            "context": {"events": events, "truth": truth, "seeds": seeds, "routes": routes},
        }
    output = tmp_path / "run"
    original_fit, original_audit = Pipeline.fit, runner.audit_candidate

    def prepare(configs, folder):
        assert len(configs) == 18
        assert (folder / "protocol.json").read_bytes() == runner.PROTOCOL.read_bytes()
        assert (folder / "requested-config.json").is_file()
        return cells, []

    def checked_fit(model, x, y, **kwargs):
        assert (output / "frozen.json").is_file()
        assert y == labels
        return original_fit(model, x, y, **kwargs)

    def checked_audit(record, data, context, folder):
        selection = runner.read_json(folder / "selection.json")
        assert set(selection["selections"]) == set(cells)
        assert len(runner.read_json(folder / "result.json")["candidates"]) == 4
        return original_audit(record, data, context, folder)

    monkeypatch.setattr(runner, "prepare_cells", prepare)
    monkeypatch.setattr(runner, "audit_candidate", checked_audit)
    monkeypatch.setattr(Pipeline, "fit", checked_fit)
    result = runner.run(output)
    assert result["status"] == "succeeded"
    assert len(result["reload_verification"]["candidates"]) == 4
    assert all(row["max_abs_error"] == 0.0 for row in result["reload_verification"]["candidates"])
    for audit in result["development_audits"]:
        assert audit["metrics"]["recall"] == 0.0
        assert set(audit["by_seed"]) == {"81001", "81002"}
        assert sum(row["metrics"]["rows"] for row in audit["by_seed"].values()) == 80
        assert set(audit["by_workflow_route"]) == {"existing_session", "new_device"}


def test_training_availability_mask_ignores_later_available_columns_and_preserves_other_missingness():
    import numpy as np
    import pytest

    from scripts.phase2.access_development import ObservedTrainingColumns

    selector = ObservedTrainingColumns().fit([[1.0, None, 8.0], [2.0, None, None]])
    transformed = selector.transform([[3.0, 999999.0, None]])
    assert transformed.shape == (1, 2)
    assert transformed[0, 0] == 3.0
    assert np.isnan(transformed[0, 1])
    np.testing.assert_equal(transformed, selector.transform([[3.0, -999999.0, None]]))
    with pytest.raises(ValueError, match="schema"):
        selector.transform([[3.0, 8.0]])


def test_protocol_expansion_uses_only_preregistered_development_seeds():
    import pytest

    from scripts.phase2 import access_development as runner

    protocol = runner.read_json(runner.PROTOCOL)
    configs = runner.expanded_configs(protocol)
    assert len(configs) == 18
    assert {config.seed for config in configs} == {81001, 81002, 81003}
    assert {config.n for config in configs} == {6000}
    protocol["seeds"] = [90001, 90002, 90003]
    with pytest.raises(ValueError, match="preregistered"):
        runner.expanded_configs(protocol)


def test_absent_journal_reports_unknown_projection_with_class_denominators():
    from uuid import UUID

    from safeflow.contracts import Money, ObservedEvent
    from safeflow.observation_projection import observation_feature_rows
    from scripts.phase2.access_development import projected_availability

    event = ObservedEvent(
        stream_id=UUID(int=1),
        event_id=UUID(int=2),
        event_seq=1,
        occurred_at=datetime(2026, 1, 1, 12, tzinfo=UTC),
        source_account_id=UUID(int=3),
        target_account_id=UUID(int=4),
        money=Money(amount_minor="10000"),
    )
    row = observation_feature_rows([event], [])[0]
    summary = projected_availability(
        [dict(event_id=str(event.event_id), **row)], [{"event_id": str(event.event_id), "is_fraud": False}]
    )
    assert summary.get("login") == {
        "fraud": {"rows": 0, "known": 0, "unknown": 0},
        "legitimate": {"rows": 1, "known": 0, "unknown": 1},
    }
    assert all(values == summary["login"] for values in summary.values())


def test_delayed_journal_availability_counts_only_records_known_at_each_payment():
    from uuid import UUID

    from safeflow.contracts import Money, ObservedEvent
    from safeflow.observation_projection import observation_feature_rows
    from safeflow.telemetry import PrepaymentObservation
    from scripts.phase2.access_development import projected_availability

    start = datetime(2026, 1, 1, 12, tzinfo=UTC)
    events = [
        ObservedEvent(
            stream_id=UUID(int=1),
            event_id=UUID(int=20 + i),
            event_seq=i + 1,
            occurred_at=start + timedelta(minutes=5 * i),
            source_account_id=UUID(int=3),
            target_account_id=UUID(int=4),
            money=Money(amount_minor="10000"),
        )
        for i in range(2)
    ]
    record = PrepaymentObservation(
        observation_id=UUID(int=90),
        source_account_id=UUID(int=3),
        kind="account_recovery",
        origin="authentication",
        occurred_at=start - timedelta(minutes=5),
        recorded_at=start + timedelta(minutes=1),
    )
    projected = observation_feature_rows(events, [record])
    assert projected[0]["seconds_since_account_recovery"] is None
    assert projected[1]["seconds_since_account_recovery"] == 600.0
    rows = [dict(event_id=str(event.event_id), **row) for event, row in zip(events, projected, strict=True)]
    truth = [{"event_id": str(event.event_id), "is_fraud": bool(i)} for i, event in enumerate(events)]
    summary = projected_availability(rows, truth)
    assert summary["account_recovery"] == {
        "fraud": {"rows": 1, "known": 1, "unknown": 0},
        "legitimate": {"rows": 1, "known": 0, "unknown": 1},
    }
    assert summary["login"]["fraud"]["unknown"] == 1
