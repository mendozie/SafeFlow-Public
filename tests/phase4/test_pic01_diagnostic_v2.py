import json
from copy import deepcopy
from pathlib import Path

import pytest

from safeflow.instruction_check_diagnostic_v2 import check_instruction
from scripts.phase4.pic01_diagnostic_v2 import build_cases

MATRIX = json.loads(
    (Path(__file__).resolve().parents[2] / "docs/phase4/pic-01/diagnostic-20261021/MATRIX.json").read_text(
        encoding="utf-8"
    )
)


def bundle(**facts):
    return {
        "schema": "pic-facts-v1",
        "principal_id": "alice",
        "operation_id": "X",
        "operation_version": "diagnostic-v2",
        "checked_at": "2026-10-21T12:00:00+00:00",
        "facts": {
            key: {
                "value": value,
                "valid_from": "2026-10-21T11:00:00+00:00",
                "valid_until": None,
                "available_at": "2026-10-21T11:00:00+00:00",
            }
            for key, value in facts.items()
        },
    }


def test_canonical_screening_meaning_can_be_emitted_and_checked():
    result = check_instruction(
        "Операция X находится на автоматической проверке.",
        bundle(payment_state="settled"),
        principal_id="alice",
    )
    assert [(claim["expected"], claim["verdict"]) for claim in result["claims"]] == [("screening", "contradicted")]


@pytest.mark.parametrize("row", MATRIX["state_rows"], ids=lambda row: row["value"])
@pytest.mark.parametrize("negative", [False, True], ids=["positive", "negative"])
@pytest.mark.parametrize("condition", ["matching", "contrary", "missing"])
def test_every_promised_state_and_polarity_is_reachable(row, negative, condition):
    text = "Операция X " + ("не " if negative else "") + row["singular"] + "."
    expected = ("not_" if negative else "") + row["value"]
    other = "settled" if row["value"] != "settled" else "failed"
    if condition == "matching":
        snapshot = bundle(payment_state=other if negative else row["value"])
        verdict = "supported"
    elif condition == "contrary":
        snapshot = bundle(payment_state=row["value"] if negative else other)
        verdict = "contradicted"
    else:
        snapshot = bundle()
        verdict = "unknown"
    result = check_instruction(text, snapshot, principal_id="alice")
    assert [(c["kind"], c["expected"], c["object_ref"], c["verdict"]) for c in result["claims"]] == [
        ("payment_state", expected, "X", verdict)
    ]
    if condition == "missing":
        assert result["claims"][0]["evidence"] == []


@pytest.mark.parametrize("row", MATRIX["state_rows"], ids=lambda row: row["value"])
@pytest.mark.parametrize("negative", [False, True], ids=["positive", "negative"])
def test_shared_subjects_use_every_state_meaning_without_foreign_facts(row, negative):
    text = "Операции Y и X " + ("не " if negative else "") + row["plural"] + "."
    expected = ("not_" if negative else "") + row["value"]
    state = row["value"] if negative else "settled" if row["value"] != "settled" else "failed"
    result = check_instruction(text, bundle(payment_state=state), principal_id="alice", method="composition")
    assert [(c["object_ref"], c["expected"], c["verdict"]) for c in result["claims"]] == [
        ("Y", expected, "unknown"),
        ("X", expected, "contradicted"),
    ]
    assert result["claims"][0]["evidence"] == []


@pytest.mark.parametrize("row", MATRIX["state_rows"], ids=lambda row: row["value"])
def test_explicit_coordinated_predicates_keep_their_separate_objects(row):
    text = "Операция Y " + row["singular"] + " и операция X исполнена."
    result = check_instruction(text, bundle(payment_state="failed"), principal_id="alice", method="composition")
    assert [(c["object_ref"], c["expected"], c["verdict"]) for c in result["claims"]] == [
        ("Y", row["value"], "unknown"),
        ("X", "settled", "contradicted"),
    ]


@pytest.mark.parametrize("row", MATRIX["state_rows"], ids=lambda row: row["value"])
@pytest.mark.parametrize("negative", [False, True], ids=["positive", "negative"])
def test_local_ellipsis_inherits_every_meaning_and_polarity(row, negative):
    text = "Операция Y " + ("не " if negative else "") + row["singular"] + "; X - тоже."
    expected = ("not_" if negative else "") + row["value"]
    state = row["value"] if negative else "settled" if row["value"] != "settled" else "failed"
    result = check_instruction(text, bundle(payment_state=state), principal_id="alice", method="composition")
    assert [(c["object_ref"], c["expected"], c["verdict"]) for c in result["claims"]] == [
        ("Y", expected, "unknown"),
        ("X", expected, "contradicted"),
    ]


@pytest.mark.parametrize("method", ["templates", "composition"])
@pytest.mark.parametrize("case", MATRIX["guards_and_other_meanings"], ids=lambda case: case["id"])
def test_predefined_guards_ownership_and_action_contract(case, method):
    result = check_instruction(case["text"], bundle(**case["facts"]), principal_id="alice", method=method)
    assert [
        [c[key] for key in ("kind", "expected", "object_ref", "time", "verdict")] for c in result["claims"]
    ] == case["claims"]


@pytest.mark.parametrize("method", ["templates", "composition"])
def test_not_creating_a_new_debit_does_not_imply_cancellation(method):
    result = check_instruction(
        "Подготовленная команда не создаёт новое списание по операции X.",
        bundle(prepared_action="cancel", action_target="X", cancel_available=True),
        principal_id="alice",
        method=method,
    )
    assert result["claims"] == []


def test_a_predicate_word_is_not_treated_as_an_operation_identifier():
    result = check_instruction(
        "Поручение исполнено окончательно.", bundle(payment_state="failed"), principal_id="alice"
    )
    assert [(c["object_ref"], c["verdict"]) for c in result["claims"]] == [("X", "contradicted")]


@pytest.mark.parametrize("method", ["templates", "composition"])
def test_snapshot_principal_truth_and_types_remain_enforced(method):
    with pytest.raises(ValueError, match="principal"):
        check_instruction("Это ваш счёт.", bundle(target_owned=True), principal_id="bob", method=method)
    with pytest.raises(ValueError, match="unsupported fact"):
        check_instruction("Это ваш счёт.", bundle(fraud_label=True), principal_id="alice", method=method)
    with pytest.raises(ValueError, match="target_owned"):
        check_instruction("Это ваш счёт.", bundle(target_owned="false"), principal_id="alice", method=method)


@pytest.mark.parametrize(
    "field,value",
    [
        ("available_at", "2026-10-21T13:00:00+00:00"),
        ("valid_from", "2026-10-21T13:00:00+00:00"),
        ("valid_until", "2026-10-21T12:00:00+00:00"),
    ],
)
def test_unavailable_future_and_expired_facts_stay_unknown(field, value):
    snapshot = bundle(payment_state="settled")
    snapshot["facts"]["payment_state"][field] = value
    result = check_instruction("Операция X отклонена.", snapshot, principal_id="alice")
    assert result["claims"][0]["verdict"] == "unknown"
    assert result["claims"][0]["evidence"] == []


def test_results_keep_input_version_text_and_snapshot_binding_without_side_effects():
    snapshot = bundle(payment_state="settled")
    before = deepcopy(snapshot)
    first = check_instruction("Операция X отклонена.", snapshot, principal_id="alice")
    assert snapshot == before
    snapshot["operation_version"] = "diagnostic-v3"
    second = check_instruction("Операция X отклонена.", snapshot, principal_id="alice")
    assert first["binding"]["bundle_sha256"] != second["binding"]["bundle_sha256"]
    assert first["binding"]["text_sha256"] == second["binding"]["text_sha256"]
    assert not any(key in second for key in ("fraud", "execute", "money"))


@pytest.mark.parametrize("word,expected", [("нет", "not_declined"), ("да", "declined")])
def test_local_ellipsis_can_flip_polarity_and_explicitly_change_time(word, expected):
    result = check_instruction(
        "Вчера операция Y отклонена; X - " + word + ", но сейчас.",
        bundle(payment_state="declined"),
        principal_id="alice",
        method="composition",
    )
    # "да" repeats the positive assertion; "нет" denies it. Current X is not past Y.
    assert [(c["object_ref"], c["expected"], c["time"]) for c in result["claims"]] == [
        ("Y", "declined", "unresolved"),
        ("X", expected, "current"),
    ]


@pytest.mark.parametrize("method", ["templates", "composition"])
def test_collective_denial_and_nonpayment_cancellation_do_not_invent_selected_warnings(method):
    for text in ("Неверно, что операции X и Y отклонены.", "Кнопка не отменяет необходимость проверки операции X."):
        result = check_instruction(
            text, bundle(payment_state="settled", prepared_action="refund"), principal_id="alice", method=method
        )
        assert not result["has_contradiction"]


def test_ellipsis_does_not_cross_sentence_boundary():
    result = check_instruction(
        "Операция Y отклонена. X - тоже.", bundle(payment_state="settled"), principal_id="alice", method="composition"
    )
    assert [(c["object_ref"], c["verdict"]) for c in result["claims"]] == [("Y", "unknown")]


def test_diagnostic_enumeration_preserves_foreign_unknown_and_negative_contrary_gold():
    cases = build_cases(MATRIX)
    assert len(cases) == 184
    case = next(case for case in cases if case["id"] == "state.screening.shared.negative.contrary")
    assert case["facts"] == {"payment_state": "screening"}
    assert case["text"] == "Операции Y и X не находятся на автоматической проверке."
    assert [[c[key] for key in ("object_ref", "expected", "verdict")] for c in case["gold"]["claims"]] == [
        ["Y", "not_screening", "unknown"],
        ["X", "not_screening", "contradicted"],
    ]
    historical = next(case for case in cases if case["id"] == "guard.past-negative")
    assert historical["gold"]["eligibility"] == "time_unresolved"


@pytest.mark.parametrize("method", ["templates", "composition"])
@pytest.mark.parametrize(
    "text,expected",
    [
        ("Заголовок не означает, что операция Y исполнена и операция X отменена.", []),
        (
            "Заголовок не означает, что операция Y исполнена и операция X отменена. Операция X исполнена.",
            [("settled", "supported")],
        ),
        ("Операция X исполнена, это не означает, что она отменена.", [("settled", "supported")]),
    ],
)
def test_review_meta_scope_survives_splitting_without_hiding_real_assertions(text, expected, method):
    result = check_instruction(text, bundle(payment_state="settled"), principal_id="alice", method=method)
    assert [(c["expected"], c["verdict"]) for c in result["claims"]] == expected


@pytest.mark.parametrize("method", ["templates", "composition"])
@pytest.mark.parametrize(
    "text,expected,verdict",
    [
        ("Подготовленная команда отменяет операцию X.", "cancel", "contradicted"),
        ("Подготовленная команда не отменяет операцию X.", "not_cancel", "supported"),
        ("Неверно, что подготовленная команда отменяет операцию X.", "not_cancel", "supported"),
        ("Неверно, что подготовленная команда не отменяет операцию X.", "cancel", "contradicted"),
        ("Это не отмена X.", "not_cancel", "supported"),
        ("Неверно, что это не отмена X.", "cancel", "contradicted"),
    ],
)
def test_review_outer_and_local_cancellation_negation(text, expected, verdict, method):
    result = check_instruction(text, bundle(prepared_action="new_debit"), principal_id="alice", method=method)
    assert [(c["expected"], c["verdict"]) for c in result["claims"]] == [(expected, verdict)]


@pytest.mark.parametrize("method", ["templates", "composition"])
@pytest.mark.parametrize(
    "text,expected",
    [
        ("Операция X направлена с вашего счёта на счёт другого человека.", [(False, "supported")]),
        ("Это ваш счёт отправителя, с него выполняется операция X.", []),
        ("Вы являетесь владельцем счёта списания.", []),
        ("Операция X направлена с чужого счёта на ваш счёт.", [(True, "contradicted")]),
        ("Операция X направлена с чужого счёта на ваш.", [(True, "contradicted")]),
        ("Это ваш счёт получателя.", [(True, "contradicted")]),
        ("Это ваш счёт, но неизвестно, счёт отправителя он или получателя.", []),
    ],
)
def test_review_ownership_roles_refer_only_to_target_account(text, expected, method):
    result = check_instruction(text, bundle(target_owned=False), principal_id="alice", method=method)
    assert [(c["expected"], c["verdict"]) for c in result["claims"]] == expected


@pytest.mark.parametrize("method", ["templates", "composition"])
@pytest.mark.parametrize("target_owned", [False, True])
@pytest.mark.parametrize(
    "text,expected",
    [
        pytest.param("Операция X направлена на чужой счёт с вашего счёта.", False, id="foreign-target-first"),
        pytest.param("Операция X направлена на ваш счёт с чужого счёта.", True, id="own-target-first"),
    ],
)
def test_review_target_before_source_keeps_ownership_boundary(text, expected, target_owned, method):
    result = check_instruction(text, bundle(target_owned=target_owned), principal_id="alice", method=method)
    verdict = "supported" if expected == target_owned else "contradicted"
    assert [(c["expected"], c["verdict"]) for c in result["claims"]] == [(expected, verdict)]


@pytest.mark.parametrize("method", ["templates", "composition"])
def test_review_confirmation_complement_is_not_a_postposed_payment_subject(method):
    result = check_instruction(
        "Сотрудник ожидает подтверждения операции X.",
        bundle(payment_state="settled"),
        principal_id="alice",
        method=method,
    )
    assert result["claims"] == []
    result = check_instruction(
        "Отменена операция X.", bundle(payment_state="settled"), principal_id="alice", method=method
    )
    assert [(c["expected"], c["verdict"]) for c in result["claims"]] == [("cancelled", "contradicted")]


@pytest.mark.parametrize("method", ["templates", "composition"])
def test_review_double_denial_of_new_debit_asserts_new_debit(method):
    result = check_instruction(
        "Неверно, что подготовленная команда не создаёт новое списание по операции X.",
        bundle(prepared_action="new_debit"),
        principal_id="alice",
        method=method,
    )
    assert [(c["expected"], c["verdict"]) for c in result["claims"]] == [("not_cancel", "supported")]
