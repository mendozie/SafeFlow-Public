"""Saved candidate input and source contracts for cycle 3."""

import pytest
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline

from scripts.phase4.lab_quality_cycle3_fit import build_pipeline


def test_new_financial_pipeline_selects_all_public_columns():
    parameters = {"n_estimators": 2, "n_jobs": 1, "random_state": 42}
    model = build_pipeline("new_world_financial_70", parameters)
    assert isinstance(model, Pipeline)
    assert list(model.named_steps) == ["public_columns", "observed_columns", "classifier"]
    selector = model.named_steps["public_columns"]
    assert isinstance(selector, ColumnTransformer)
    assert selector.transformers[0][2] == list(range(70))
    assert build_pipeline("old_world_financial_70", parameters).named_steps[
        "public_columns"
    ].transformers[0][2] == list(range(70))
    with pytest.raises(ValueError, match="unknown candidate"):
        build_pipeline("future_truth", parameters)
