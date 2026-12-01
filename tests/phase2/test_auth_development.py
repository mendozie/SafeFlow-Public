import pytest

from safeflow.experiment import digest, write_json
from scripts.phase2.auth_development import final_stage


@pytest.mark.parametrize("selected", [None, "invalid"])
def test_auth_final_worlds_not_consumed_for_absent_or_infeasible_choice(tmp_path, monkeypatch, selected):
    from scripts.phase2 import auth_datasets

    def forbidden(*args, **kwargs):
        raise AssertionError("consumed unearned final worlds")

    monkeypatch.setattr(auth_datasets, "prepare_datasets", forbidden)
    candidates = [{"candidate_id": "invalid", "condition": "capability", "validation": {"feasible": False}}]
    write_json(tmp_path / "candidates.json", candidates)
    selection = {"selected": {"capability": selected}, "candidates_sha256": digest(tmp_path / "candidates.json")}
    write_json(tmp_path / "selection.json", selection)
    if selected:
        with pytest.raises(ValueError, match="feasible"):
            final_stage(tmp_path, [], selection, {})
    else:
        records, result = final_stage(tmp_path, [], selection, {})
        assert records == []
        assert result["quality_gate"] is False
        assert result["final_worlds_scored"] == 0
