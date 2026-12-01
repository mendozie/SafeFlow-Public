import pytest

from safeflow.generator import GeneratorConfig, generate


@pytest.mark.parametrize("scenario", ["ato", "social_engineering"])
def test_selected_mechanism_preserves_exact_fraud_count_and_replay(scenario):
    data = generate(GeneratorConfig(n=101, fraud_ratio="0.1"), fraud_scenario=scenario)
    fraud = [row for row in data.truth if row.is_fraud]
    assert len(fraud) == 10
    assert {row.scenario for row in fraud} == {scenario}
    assert len(data.events) == 101
    assert data == generate(GeneratorConfig(n=101, fraud_ratio="0.1"), fraud_scenario=scenario)


def test_unknown_mechanism_is_rejected_instead_of_silently_using_mixed():
    with pytest.raises(ValueError, match="fraud_scenario"):
        generate(GeneratorConfig(n=2), fraud_scenario="other")


@pytest.mark.parametrize("fraction,expected", [("0", 0), ("0.25", 3), ("1", 10)])
def test_mixture_fraction_counts_attempts_with_half_up_rounding(fraction, expected):
    data = generate(GeneratorConfig(n=101, fraud_ratio="0.1"), ato_fraction=fraction)
    assert sum(row.scenario == "ato" for row in data.truth) == expected
    assert sum(row.scenario == "social_engineering" for row in data.truth) == 10 - expected
    assert sum(not row.is_fraud for row in data.truth) == 91
    assert data == generate(GeneratorConfig(n=101, fraud_ratio="0.1"), ato_fraction=fraction)


@pytest.mark.parametrize("fraction", ["NaN", "-0.1", "1.1", "invalid"])
def test_invalid_mixture_cannot_create_a_dataset(fraction):
    with pytest.raises(ValueError, match="ato_fraction"):
        generate(GeneratorConfig(n=20), ato_fraction=fraction)
