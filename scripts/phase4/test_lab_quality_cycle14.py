import numpy as np
import pytest

from scripts.phase4.lab_quality_cycle14 import profile_index, robust_group_weights, temporal_case_split


def test_case_split_keeps_versions_together_and_purges_boundary_overlap():
    datasets = np.array(["d"] * 8 * 2)
    cases = np.tile(["a", "a", "b", "b", "c", "c", "d", "d"], 2)
    times = np.tile([0, 1, 2, 8, 3, 4, 9, 10], 2)
    early, late, audit = temporal_case_split(datasets, cases, times, fraction=0.5)
    assert early.tolist() == [True, True, False, False, False, False, False, False] * 2
    assert late.tolist() == [False, False, False, False, True, True, True, True] * 2
    assert audit["d"]["purged_cases"] == 1


def test_group_weighting_preserves_total_but_increases_hard_group_mass():
    worlds = np.array(["easy", "easy", "hard", "hard"])
    statuses = np.zeros(4, dtype=int)
    labels = np.array([0, 1, 0, 1])
    scores = np.array([0.1, 0.9, 0.6, 0.4])
    weights, audit = robust_group_weights(worlds, statuses, labels, scores, np.ones(4, bool), minimum=1)
    assert weights.sum() == pytest.approx(0.8)
    assert weights[2] == weights[3] > weights[0] == weights[1]
    assert audit["changed"] and audit["hard_group_mass_increased"]


def test_inner_heldout_alone_determines_weights():
    worlds = np.array(["easy", "easy", "hard", "hard"] * 2)
    labels = np.array([0, 1, 0, 1] * 2)
    scores = np.array([0.1, 0.9, 0.6, 0.4, 0.1, 0.9, 0.6, 0.4])
    mask = np.array([True] * 4 + [False] * 4)
    first, _ = robust_group_weights(worlds, np.zeros(8), labels, scores, mask, minimum=1)
    scores[~mask] = [0.99, 0.01, 0.01, 0.99]
    second, _ = robust_group_weights(worlds, np.zeros(8), labels, scores, mask, minimum=1)
    np.testing.assert_array_equal(first, second)


def test_profile_assignment_is_case_stable_without_private_inputs():
    a = profile_index("d", "nominal", "case", 29140, 5)
    assert a == profile_index("d", "nominal", "case", 29140, 5)
    assert 0 <= a < 5
    with pytest.raises(ValueError):
        profile_index("d", "nominal", "case", 29140, 0)


def test_variant_creates_audit_directory_and_rejects_overwrite(tmp_path):
    from safeflow.experiment import digest
    from scripts.phase4.lab_quality_cycle14 import save_variant

    row = {"dataset_id": "tiny", "matrix_sha256": "parent"}
    actual = save_variant(tmp_path, "A", "nominal", row, {"X": np.zeros((2, 3))}, {"rows": 2})
    root = tmp_path / "A/worlds/nominal"
    assert digest(root / actual["audit"]) == actual["audit_sha256"]
    assert digest(root / actual["matrix"]) == actual["matrix_sha256"]
    with pytest.raises(ValueError, match="already exists"):
        save_variant(tmp_path, "A", "nominal", row, {"X": np.ones((2, 3))}, {})
