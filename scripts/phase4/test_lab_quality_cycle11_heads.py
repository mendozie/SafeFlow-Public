"""Public confirmation heads retain their behavior with appended context."""

import numpy as np
import pytest
from joblib import dump, load
from sklearn.tree import DecisionTreeClassifier

from scripts.phase4.lab_quality_confirmation_heads import ConfirmationHeadsClassifier
from scripts.phase4.lab_quality_cycle11_heads import GlobalContextHeadsClassifier


def _rows():
    x = np.zeros((16, 85), dtype=np.float64)
    x[:, 0] = np.arange(16) % 4
    x[:, 61] = np.arange(16) < 8
    x[:, 62] = 1.0 - x[:, 61]
    x[:, 84] = np.arange(16) % 2
    y = np.asarray([0, 1, 1, 0] * 4)
    return x, y


def test_eighty_five_column_adapter_matches_frozen_heads():
    x, y = _rows()
    base = DecisionTreeClassifier(max_depth=2, random_state=42)
    old = ConfirmationHeadsClassifier(base).fit(x, y)
    extended = GlobalContextHeadsClassifier(base, feature_count=85).fit(x, y)
    np.testing.assert_array_equal(extended.predict_proba(x), old.predict_proba(x))


def test_appended_public_context_is_available_to_both_heads():
    x, y = _rows()
    x[:, :61] = 0.0
    x[:, 65:85] = 0.0
    context = np.tile(np.asarray([0.0, 1.0, 1.0, 0.0]), 4)
    extended = np.column_stack((x, context))
    model = GlobalContextHeadsClassifier(DecisionTreeClassifier(max_depth=1, random_state=42), feature_count=86).fit(
        extended, y
    )
    predictions = model.predict_proba(extended)[:, 1]
    assert np.all(predictions[context == 1.0] == 1.0)
    assert np.all(predictions[context == 0.0] == 0.0)


def test_adapter_rejects_wrong_width_and_status():
    x, y = _rows()
    model = GlobalContextHeadsClassifier(DecisionTreeClassifier(), feature_count=86)
    with pytest.raises(ValueError, match="86-column"):
        model.fit(x, y)
    extended = np.column_stack((x, np.zeros(len(x))))
    extended[0, 61] = 0.0
    with pytest.raises(ValueError, match="exactly one"):
        model.fit(extended, y)


def test_extended_head_scores_reload_exactly(tmp_path):
    x, y = _rows()
    extended = np.column_stack((x, np.zeros((len(x), 11))))
    extended[:, 85] = np.arange(len(x)) % 2
    model = GlobalContextHeadsClassifier(DecisionTreeClassifier(max_depth=2, random_state=42), feature_count=96).fit(
        extended, y
    )
    expected = model.predict_proba(extended)
    artifact = tmp_path / "heads.joblib"
    dump(model, artifact)
    reloaded = load(artifact)
    np.testing.assert_array_equal(reloaded.predict_proba(extended), expected)
    assert reloaded.n_features_in_ == 96
