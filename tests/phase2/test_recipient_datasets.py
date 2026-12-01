import pytest

from safeflow.access_generator import AccessGeneratorConfig, generate_access
from scripts.phase2.recipient_datasets import final_interval_split


def test_final_split_keeps_whole_preparation_and_sufficient_untouched_events():
    dataset = generate_access(AccessGeneratorConfig(n=600, seed=42, fraud_ratio="0.20", duration_days=2))
    split = final_interval_split(dataset, history_rows=100, min_scored=400)
    chosen = set(split["parts"]["test"])
    assert len(chosen) >= 400
    assert not chosen.intersection(str(e.event_id) for e in dataset.events[:100])
    boundary = dataset.events[100].occurred_at
    for plan in dataset.case_plans:
        flags = [str(p.event_id) in chosen for p in plan.public.payments]
        assert all(flags) or not any(flags)
        if any(flags):
            assert all(a.occurred_at >= boundary for a in plan.public.actions)
    with pytest.raises(ValueError, match="minimum"):
        final_interval_split(dataset, history_rows=100, min_scored=600)


def test_saved_public_matrix_excludes_private_metadata_and_preserves_ids(tmp_path):
    import numpy as np

    from safeflow.order_ablation import full_interval_split
    from scripts.phase2.recipient_datasets import save_dataset

    config = AccessGeneratorConfig(n=600, seed=42, fraud_ratio="0.20", duration_days=2)
    dataset = generate_access(config)
    dataset.private_infrastructure = {"secret_role": "attacker"}
    dataset.recipient_traces = []
    record = save_dataset(tmp_path, "fixture", "mechanistic", config, dataset, full_interval_split(dataset))
    with np.load(tmp_path / record["path"] / "matrix.npz", allow_pickle=False) as arrays:
        assert arrays["X"].shape == (600, 51)
        assert arrays["event_ids"].tolist() == [str(e.event_id) for e in dataset.events]
        assert arrays["is_fraud"].tolist() == [int(t.is_fraud) for t in dataset.truth]
        assert arrays["X"].dtype == np.float64
    with pytest.raises(FileExistsError):
        save_dataset(tmp_path, "fixture", "mechanistic", config, dataset, full_interval_split(dataset))


def test_h2_projection_is_causal_world_local_and_invariant_to_private_truth(tmp_path):
    from copy import deepcopy

    import numpy as np

    from safeflow.observation_projection import OBSERVATION_FEATURE_NAMES, observation_feature_rows
    from safeflow.order_ablation import full_interval_split
    from safeflow.recipient_generator import RecipientGeneratorConfig, generate_recipients
    from scripts.phase2.recipient_datasets import save_dataset

    config = RecipientGeneratorConfig(n=120, clients=6, fraud_ratio="0.20")
    first = generate_recipients(config)
    second = generate_recipients(config.model_copy(update={"seed": 82002}))

    def matrix(dataset, count=None):
        rows = observation_feature_rows(dataset.events[:count], dataset.observations)
        return np.asarray([[r[k] for k in OBSERVATION_FEATURE_NAMES] for r in rows], dtype=float)

    expected = matrix(first)
    np.testing.assert_array_equal(expected[:60], matrix(first, 60))
    matrix(second)
    np.testing.assert_array_equal(expected, matrix(first))
    changed = deepcopy(first)
    changed.truth = [
        truth.model_copy(update={"is_fraud": not truth.is_fraud, "observed_label": not truth.observed_label})
        for truth in first.truth
    ]
    changed.private_infrastructure = {"arbitrary_private_label": "must_not_reach_features"}
    changed.recipient_traces = []
    split = full_interval_split(first)
    records = [
        save_dataset(tmp_path, name, "mechanistic", config, data, split)
        for name, data in (("original", first), ("counterfactual", changed))
    ]
    with (
        np.load(tmp_path / records[0]["path"] / "matrix.npz") as a,
        np.load(tmp_path / records[1]["path"] / "matrix.npz") as b,
    ):
        np.testing.assert_array_equal(a["X"], b["X"])
        assert not np.array_equal(a["is_fraud"], b["is_fraud"])
