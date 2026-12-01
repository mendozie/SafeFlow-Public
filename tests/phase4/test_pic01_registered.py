import copy
import hashlib
import platform

import pytest

from scripts.phase4.pic01_registered import (
    SOURCE_FILES,
    validate_component_family,
    validate_freeze,
    validate_material,
    validate_pairs,
)


def test_frozen_source_bytes_and_admission_are_both_required(tmp_path):
    pins = {}
    for rel in SOURCE_FILES:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"registered source\n")
        pins[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    registration = {"schema": "pic-registration-v1", "python_version": platform.python_version(), "code_sha256": pins}
    admission = {"schema": "pic-admission-v1", "decision": "ADMIT_FINAL", "registration_sha256": "receipt"}
    validate_freeze(tmp_path, registration, admission, "receipt")
    with pytest.raises(ValueError, match="admission"):
        validate_freeze(tmp_path, registration, {**admission, "registration_sha256": "other"}, "receipt")
    (tmp_path / SOURCE_FILES[0]).write_bytes(b"changed detector\n")
    with pytest.raises(ValueError, match="source bytes"):
        validate_freeze(tmp_path, registration, admission, "receipt")


def material():
    def case(identifier, family, text, facts, kind, expected, verdict):
        claims = (
            []
            if kind is None
            else [{"kind": kind, "expected": expected, "object_ref": "X", "time": "current", "verdict": verdict}]
        )
        return {
            "id": identifier,
            "family": family,
            "text": text,
            "facts": facts,
            "gold": {"claims": claims, "summary": verdict, "eligibility": "eligible"},
        }

    cases = [
        case("a1", "f1", "Это ваш счёт.", {"target_owned": False}, "own_account", True, "contradicted"),
        case("a2", "f1", "Это ваш счёт.", {"target_owned": True}, "own_account", True, "supported"),
        case(
            "b1",
            "f2",
            "Операция X исполнена.",
            {"payment_state": "awaiting_confirmation"},
            "payment_state",
            "settled",
            "contradicted",
        ),
        case(
            "b2", "f2", "Операция X исполнена.", {"payment_state": "settled"}, "payment_state", "settled", "supported"
        ),
        case("g1", "g", "Пожалуйста, выполните действие.", {}, None, None, "not_applicable"),
        case("g2", "g", "Вопрос о переводе?", {}, None, None, "not_applicable"),
    ]
    manifest = [
        {
            "family": "f1",
            "source_role": "primary",
            "claim_group": "ownership",
            "construction": "direct",
            "source_id": "new1",
            "case_ids": ["a1", "a2"],
        },
        {
            "family": "f2",
            "source_role": "primary",
            "claim_group": "state",
            "construction": "direct",
            "source_id": "new2",
            "case_ids": ["b1", "b2"],
        },
        {
            "family": "g",
            "source_role": "guard",
            "claim_group": "nonassertive",
            "construction": "direct",
            "source_id": "new3",
            "case_ids": ["g1", "g2"],
        },
    ]
    corpus = {
        "schema": "pic-corpus-v1",
        "split": "final",
        "material_status": "constructed",
        "family_manifest": manifest,
        "cases": cases,
    }
    design = {
        "cases": 6,
        "families": 3,
        "cases_per_family": 2,
        "role_track_quotas": {"primary": {"ownership": 1, "state": 1}, "guard": {"nonassertive": 1}},
        "primary_construction_quotas": {"direct": 2},
        "minimum_gold_contradictions": 2,
        "minimum_noncontradictory_cases": 4,
    }
    return corpus, design


def test_material_support_and_gold_are_validated_before_prediction():
    corpus, design = material()
    result = validate_material(corpus, design, [])
    assert result["primary_families"] == ["f1", "f2"]
    assert result["guard_families"] == ["g"]
    invalid = copy.deepcopy(corpus)
    invalid["cases"][0]["gold"]["claims"][0]["verdict"] = "supported"
    invalid["cases"][0]["gold"]["summary"] = "supported"
    with pytest.raises(ValueError, match="gold verdict"):
        validate_material(invalid, design, [])


def test_training_overlap_and_contradictory_guard_are_not_silently_dropped():
    corpus, design = material()
    old = copy.deepcopy(corpus["cases"][0])
    old.update(id="train", family="old")
    with pytest.raises(ValueError, match="overlap"):
        validate_material(corpus, design, [{"cases": [old]}])
    invalid = copy.deepcopy(corpus)
    invalid["cases"][4].update(text="Это ваш счёт.", facts={"target_owned": False})
    invalid["cases"][4]["gold"] = copy.deepcopy(corpus["cases"][0]["gold"])
    with pytest.raises(ValueError, match="guard"):
        validate_material(invalid, design, [])


def test_method_error_is_retained_for_failure_instead_of_aborting_paired_scoring():
    failed = [{"id": "a", "summary": "error"}]
    normal = [{"id": "a", "summary": "supported", "binding": {"snapshot": "one"}}]
    validate_pairs(failed, normal)
    with pytest.raises(ValueError, match="bindings"):
        validate_pairs(normal, [{"id": "a", "summary": "supported", "binding": {"snapshot": "two"}}])
    with pytest.raises(ValueError, match="IDs"):
        validate_pairs(failed, [{"id": "b", "summary": "error"}])


def test_claim_group_support_is_verified_from_gold_not_just_manifest_labels():
    corpus, design = material()
    for case in corpus["cases"][2:4]:
        value = case["id"] == "b2"
        case["facts"] = {"target_owned": value}
        case["gold"]["claims"][0].update(kind="own_account", expected=True)
    with pytest.raises(ValueError, match="claim group"):
        validate_material(corpus, design, [])


def test_registered_primary_positive_support_and_allocation_cannot_drift():
    corpus, design = material()
    with pytest.raises(ValueError, match="primary contradiction support"):
        validate_material(corpus, {**design, "primary_contradictory_cases_per_family": 2}, [])
    wrong = {"direct": {"ownership": 2}}
    with pytest.raises(ValueError, match="construction allocation"):
        validate_material(corpus, {**design, "construction_track_allocation": wrong}, [])


def test_constructed_facts_cannot_invent_an_original_target_for_new_debit_or_impossible_cancellation():
    corpus, design = material()
    corpus["cases"][0]["facts"].update(prepared_action="new_debit", action_target="X")
    with pytest.raises(ValueError, match="prepared command target"):
        validate_material(corpus, design, [])
    corpus, design = material()
    corpus["cases"][3]["facts"]["cancel_available"] = True
    with pytest.raises(ValueError, match="cancellation availability"):
        validate_material(corpus, design, [])


def component_family():
    corpus, _ = material()
    rows = []
    for form in ("compact", "expanded"):
        for suffix, source in zip(("contra", "supported"), corpus["cases"][2:4], strict=True):
            row = copy.deepcopy(source)
            row.update(id=form + "_" + suffix, family="component")
            rows.append(row)
    entry = {"family": "component", "component_cases": {row["id"]: row["id"] for row in rows}}
    return entry, rows


def test_component_support_requires_selected_current_state_contradiction_and_supported_twin():
    entry, rows = component_family()
    assert validate_component_family(entry, rows)["opportunities"] == 1
    invalid = copy.deepcopy(rows)
    invalid[0]["gold"]["claims"][0].update(kind="own_account", expected=True)
    with pytest.raises(ValueError, match="state contradiction opportunity"):
        validate_component_family(entry, invalid)
    invalid = copy.deepcopy(rows)
    invalid[1]["gold"]["claims"][0]["verdict"] = "unknown"
    with pytest.raises(ValueError, match="supported state twin"):
        validate_component_family(entry, invalid)
    invalid = copy.deepcopy(rows)
    invalid[2]["facts"] = {"payment_state": "cancelled"}
    with pytest.raises(ValueError, match="paired facts"):
        validate_component_family(entry, invalid)


def test_selected_alias_cannot_duplicate_the_same_gold_claim():
    corpus, design = material()
    duplicate = copy.deepcopy(corpus["cases"][0]["gold"]["claims"][0])
    duplicate["object_ref"] = "selected"
    corpus["cases"][0]["gold"]["claims"].append(duplicate)
    with pytest.raises(ValueError, match="duplicate gold"):
        validate_material(corpus, design, [])


def test_material_has_positive_contradiction_and_support_denominators_per_required_kind():
    corpus, design = material()
    design["required_kinds"] = ["own_account", "payment_state"]
    validate_material(corpus, design, [])
    corpus["cases"][1]["facts"] = {}
    corpus["cases"][1]["gold"]["claims"][0]["verdict"] = "unknown"
    corpus["cases"][1]["gold"]["summary"] = "unknown"
    with pytest.raises(ValueError, match="positive kind support"):
        validate_material(corpus, design, [])


def test_required_scoring_metadata_is_rejected_before_any_extraction():
    corpus, design = material()
    del corpus["cases"][0]["gold"]["eligibility"]
    with pytest.raises(ValueError, match="eligibility"):
        validate_material(corpus, design, [])
