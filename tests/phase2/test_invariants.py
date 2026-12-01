from safeflow.contracts import Money
from safeflow.features import feature_rows
from safeflow.generator import GeneratorConfig, generate
from safeflow.rules import evaluate_rules


def test_relabelled_dataset_cannot_change_detector_inputs_or_outputs():
    clean = generate(GeneratorConfig(n=600, fraud_ratio="0.2"))
    relabelled = generate(GeneratorConfig(n=600, fraud_ratio="0.2", label_noise_ratio="1"))
    assert [t.observed_label for t in clean.truth] != [t.observed_label for t in relabelled.truth]
    clean_features = feature_rows(clean.events)
    relabelled_features = feature_rows(relabelled.events)
    assert clean_features == relabelled_features
    assert [evaluate_rules(row) for row in clean_features] == [evaluate_rules(row) for row in relabelled_features]


def test_future_change_cannot_rewrite_past_features_or_decisions():
    data = generate(GeneratorConfig(n=600, fraud_ratio="0.2"))
    before = feature_rows(data.events)
    changed = list(data.events)
    changed[400] = changed[400].model_copy(update={"money": Money(amount_minor="99999999"), "recipient_new": False})
    after = feature_rows(changed)
    assert before[:400] == after[:400]
    assert [evaluate_rules(row) for row in before[:400]] == [evaluate_rules(row) for row in after[:400]]
    assert before[400] != after[400]
