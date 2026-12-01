"""Contract checks for the algorithm-only development probe."""

from scripts.phase4.lab_quality_algorithm_probe import assess_frozen_scores, normalized_import_ast


def _rows(positive_score):
    return {
        "labels": [1] + [0] * 200,
        "truth": [1] + [0] * 200,
        "scores": [positive_score] + [0.1] * 200,
    }


def test_stress_keeps_one_nominal_threshold_even_when_reselection_would_pass():
    nominal = {key: _rows(0.9) for key in ("a", "b")}
    stress = {"rapid": {"stress": _rows(0.7)}}

    result = assess_frozen_scores(nominal, stress)

    assert result["selection"]["threshold"] == 0.9
    assert result["conditions"]["nominal"]["all_groups_passed"] is True
    assert result["conditions"]["rapid"]["groups"]["stress"]["flagged_rows"] == 0
    assert result["conditions"]["rapid"]["all_groups_passed"] is False


def test_import_only_byte_drift_preserves_behavior_but_logic_change_does_not(tmp_path):
    frozen = tmp_path / "frozen.py"
    current = tmp_path / "current.py"
    changed = tmp_path / "changed.py"
    frozen.write_text("from math import sin, cos\n\ndef measure(x):\n    return sin(x) + cos(x)\n")
    current.write_text("from math import sin\nfrom math import cos\n\ndef measure(x):\n    return sin(x) + cos(x)\n")
    changed.write_text("from math import sin\nfrom math import cos\n\ndef measure(x):\n    return sin(x) - cos(x)\n")

    assert normalized_import_ast(frozen) == normalized_import_ast(current)
    assert normalized_import_ast(frozen) != normalized_import_ast(changed)
