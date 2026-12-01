import pytest

from scripts.phase4.rr_core import (
    THRESHOLD_PAIRS,
    AttemptRecord,
    Instruction,
    SenderObservation,
    SettledRecord,
    policy_action,
    sender_snapshot,
)


def test_new_context_challenges_on_two_points_without_any_truth_input():
    instruction = Instruction("world", "target", "owner", "payee", 1000, 10000000, 50)
    result = sender_snapshot(instruction, SenderObservation("new"))
    assert result["score"] == 3  # changed context 2 plus new settled-history recipient 1


def test_amount_and_velocity_require_available_past_history():
    instruction = Instruction("world", "target", "owner", "payee", 4000, 10000000, 50)
    past = tuple(SettledRecord("world", str(i), "owner", "payee", 1000,
                              9999900, 9999900, i) for i in range(5))
    attempts = tuple(AttemptRecord("world", str(i), "owner", 9999900, i) for i in range(3))
    result = sender_snapshot(instruction, SenderObservation("known", past, attempts))
    assert result["score"] == 2
    assert result["unusual_amount"] is True
    assert result["velocity"] is True


def test_cutoff_excludes_late_current_other_world_and_equal_sequence():
    item = Instruction("w", "p", "s", "r", 4000, 10000000, 10)
    records = (SettledRecord("w", "late", "s", "r", 1000, 9999990, 10000001, 1),
               SettledRecord("w", "p", "s", "r", 1000, 9999990, 9999990, 1),
               SettledRecord("other", "x", "s", "r", 1000, 9999990, 9999990, 1),
               SettledRecord("w", "equal", "s", "r", 1000, 10000000, 10000000, 10))
    result = sender_snapshot(item, SenderObservation("unknown", records))
    assert result["score"] == 2
    assert result["unusual_amount"] is None
    assert sender_snapshot(item, SenderObservation("known", records + (
        SettledRecord("w", "earlier_receipt", "s", "r", 1000, 10000000, 10000000, 9),))) ["score"] == 0


def test_registered_action_priority_and_mimic_twins():
    item = Instruction("w", "p", "s", "r", 1000, 10000000, 10)
    history = (SettledRecord("w", "old", "s", "r", 1000, 9999990, 9999990, 1),)
    lawful = sender_snapshot(item, SenderObservation("known", history))
    ato_mimic = sender_snapshot(item, SenderObservation("known", history))
    assert lawful == ato_mimic
    assert lawful["score"] == 0
    assert [policy_action(0, p) for p in THRESHOLD_PAIRS] == [
        "independent_challenge", "allow", "allow", "allow", "allow", "allow", "independent_challenge", "allow", "allow"]
    assert policy_action(6, (0, 6)) == "final_decline"


def test_impossible_settlement_clock_is_rejected_before_policy():
    with pytest.raises(ValueError, match="settlement_availability_precedes_execution"):
        SettledRecord("w", "p", "s", "r", 1000, 1001, 999, 1)


def test_confirmation_window_anchors_initial_suspension_and_moscow_calendar():
    from datetime import UTC, datetime

    from scripts.phase4.rr_core import confirmation_deadline
    # Logical occurrence on 13th is irrelevant: receipt/suspension on 14th in Moscow.
    suspended = int(datetime(2026, 10, 13, 22, 0, tzinfo=UTC).timestamp())
    expected = int(datetime(2026, 10, 15, 21, 0, tzinfo=UTC).timestamp())
    assert confirmation_deadline(suspended) == expected
