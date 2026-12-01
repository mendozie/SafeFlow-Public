import pytest

from safeflow.experiment import digest, write_json
from scripts.phase2.recipient_development import final_stage


def test_invalid_positive_selection_cannot_consume_final_worlds(tmp_path, monkeypatch):
    from scripts.phase2 import recipient_datasets

    def forbidden_generation(*args, **kwargs):
        raise AssertionError("final worlds consumed before candidate validation")

    monkeypatch.setattr(recipient_datasets, "prepare_datasets", forbidden_generation)
    candidates = [{"candidate_id": "invalid", "condition": "mechanistic", "validation": {"feasible": False}}]
    write_json(tmp_path / "candidates.json", candidates)
    choice = {"selected": {"mechanistic": "invalid"}, "candidates_sha256": digest(tmp_path / "candidates.json")}
    write_json(tmp_path / "selection.json", choice)
    with pytest.raises(ValueError, match="feasible"):
        final_stage(tmp_path, [], choice, {})
