import hashlib
import json
import sys
from pathlib import Path

from scripts.phase4 import pic01_run


def test_run_from_other_directory_keeps_portable_hashes_and_full_case_denominator(tmp_path, monkeypatch):
    corpus = {
        "schema": "pic-corpus-v1",
        "split": "development",
        "cases": [
            {
                "id": "probe",
                "family": "probe",
                "text": "Это ваш счёт.",
                "facts": {"target_owned": False},
                "gold": {
                    "summary": "contradicted",
                    "eligibility": "eligible",
                    "claims": [
                        {
                            "kind": "own_account",
                            "expected": True,
                            "object_ref": "X",
                            "time": "current",
                            "verdict": "contradicted",
                        }
                    ],
                },
            }
        ],
    }
    source = tmp_path / "input.json"
    source.write_text(json.dumps(corpus, ensure_ascii=False), encoding="utf-8")
    output = tmp_path / "run"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "")  # The source archive can be used without a Git executable.
    monkeypatch.setattr(sys, "argv", ["pic01_run", "--corpus", str(source), "--output", str(output)])
    pic01_run.main()
    result = json.loads((output / "result.json").read_text(encoding="utf-8"))
    assert result["corpus_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert result["git_head"] is None and result["working_tree_clean"] is None
    assert all(not Path(key).is_absolute() and ":" not in key for key in result["code_sha256"])
    assert "safeflow/instruction_check.py" in result["code_sha256"]
    assert result["results"][0]["metrics"]["counts"]["cases"] == 1
    assert result["results"][0]["metrics"]["counts"]["correct_contradictions"] == 1


def test_development_runner_refuses_final_before_writing_output(tmp_path, monkeypatch):
    import pytest

    source = tmp_path / "final.json"
    source.write_text(json.dumps({"schema": "pic-corpus-v1", "split": "final", "cases": []}), encoding="utf-8")
    output = tmp_path / "forbidden"
    monkeypatch.setattr(sys, "argv", ["pic01_run", "--corpus", str(source), "--output", str(output)])
    with pytest.raises(ValueError, match="development only"):
        pic01_run.main()
    assert not output.exists()


def test_selection_requires_explicit_stage_and_is_never_reported_as_final(tmp_path, monkeypatch):
    import pytest

    source = tmp_path / "selection.json"
    source.write_text(json.dumps({"schema": "pic-corpus-v1", "split": "selection", "cases": []}), encoding="utf-8")
    output = tmp_path / "selection-output"
    args = ["pic01_run", "--corpus", str(source), "--output", str(output)]
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(ValueError, match="selection"):
        pic01_run.main()
    assert not output.exists()
    monkeypatch.setattr(sys, "argv", [*args, "--split", "selection"])
    pic01_run.main()
    result = json.loads((output / "result.json").read_text(encoding="utf-8"))
    assert result["split"] == "selection"
    assert result["verdict"] == "SELECTION_DIAGNOSTIC_ONLY"
    assert b"\r\n" not in (output / "result.json").read_bytes()


def test_unexpected_extractor_exception_retains_case_and_gold_denominators(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("controlled extractor failure")

    monkeypatch.setattr(pic01_run, "check_instruction", broken)
    case = {
        "id": "one",
        "family": "f",
        "text": "Это ваш счёт.",
        "facts": {"target_owned": False},
        "gold": {
            "claims": [
                {
                    "kind": "own_account",
                    "expected": True,
                    "object_ref": "X",
                    "time": "current",
                    "verdict": "contradicted",
                }
            ],
            "summary": "contradicted",
            "eligibility": "eligible",
        },
    }
    result, rows = pic01_run.evaluate({"cases": [case]}, "templates")
    counts = result["metrics"]["counts"]
    assert counts["cases"] == counts["error"] == counts["gold_contradictions"] == 1
    assert counts["correct_contradictions"] == 0
    assert rows[0]["error"] == "RuntimeError: controlled extractor failure"
