"""Cycle-11 projection preserves frozen observations and identifiers."""

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from scripts.phase4.lab_quality_cycle11 import append_context_96
from scripts.phase4.lab_quality_global_context import GLOBAL_CONTEXT_FEATURE_NAMES
from scripts.phase4.lab_quality_report_density import project_report_density


def _events():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    return [
        {
            "event_id": f"event-{index}",
            "source_account_id": "payer",
            "target_account_id": "receiver",
            "occurred_at": (start + timedelta(days=index * 2)).isoformat(),
            "money": {"amount_minor": "100000", "currency": "RUB"},
        }
        for index in range(2)
    ]


def _source(path, events, *, corrupt_density=False, reverse_ids=False):
    density = project_report_density(events, [], [])
    x = np.zeros((len(events), 85), dtype=np.float64)
    x[:, 61] = 1.0
    x[:, 71:85] = density
    if corrupt_density:
        x[0, 71] += 1.0
    ids = [row["event_id"] for row in events]
    if reverse_ids:
        ids.reverse()
    np.savez_compressed(
        path,
        X=x,
        observed_labels=np.asarray([0, 1]),
        is_fraud=np.asarray([0, 1]),
        part=np.asarray(["train", "validation"]),
        event_ids=np.asarray(ids),
        case_ids=np.asarray(["case-0", "case-1"]),
    )
    return x


def test_public_context_append_preserves_all_eighty_five_columns_and_row_identity(tmp_path):
    events = _events()
    source, target = tmp_path / "old.npz", tmp_path / "new.npz"
    old = _source(source, events)
    audit = append_context_96(source, events, [], [], target)
    with np.load(target, allow_pickle=False) as saved:
        assert saved["X"].shape == (2, 96)
        np.testing.assert_array_equal(saved["X"][:, :85], old)
        assert saved["event_ids"].tolist() == ["event-0", "event-1"]
        assert saved["case_ids"].tolist() == ["case-0", "case-1"]
        assert saved["part"].tolist() == ["train", "validation"]
        assert saved["observed_labels"].tolist() == [0, 1]
        assert saved["is_fraud"].tolist() == [0, 1]
        assert np.isfinite(saved["X"][:, 85:]).all()
    assert audit["old_85_preserved"] and audit["old_density_14_exact"]
    assert audit["new_feature_names"] == list(GLOBAL_CONTEXT_FEATURE_NAMES)


@pytest.mark.parametrize("corrupt_density,reverse_ids", [(True, False), (False, True)])
def test_projection_rejects_old_density_or_event_mismatch(tmp_path, corrupt_density, reverse_ids):
    events = _events()
    source, target = tmp_path / "old.npz", tmp_path / "new.npz"
    _source(source, events, corrupt_density=corrupt_density, reverse_ids=reverse_ids)
    with pytest.raises(AssertionError, match="public density/event parity"):
        append_context_96(source, events, [], [], target)
    assert not target.exists()
