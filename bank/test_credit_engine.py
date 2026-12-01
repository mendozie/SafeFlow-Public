import json
from datetime import datetime, timedelta
from unittest import TestCase

from bank.credit_engine import CreditError, advance, execute, new_facility, view


def at(value):
    return datetime.fromisoformat(value + "+03:00")


class CreditEngineTests(TestCase):
    def facility(self):
        return execute(
            new_facility(10_000_000, at("2026-09-01T00:00:00")), {"type": "accept"}, at("2026-09-01T00:00:00")
        )

    def spend(self, s, key, amount, date, kind="purchase"):
        s = execute(
            s, {"type": "reserve", "operation_id": key, "amount_minor": amount, "operation_kind": kind}, at(date)
        )
        return execute(s, {"type": "settle", "operation_id": key}, at(date))

    def repay(self, s, key, amount, date):
        return execute(s, {"type": "repay", "operation_id": key, "amount_minor": amount}, at(date))

    def test_example_one_statement_and_timely_payoff(self):
        s = self.spend(self.facility(), "buy", 1_000_000, "2026-09-30T10:00:00")
        s = advance(s, at("2026-10-01T00:00:00"))
        self.assertEqual(view(s)["minimum_due_minor"], 50_000)
        self.assertEqual(view(s)["full_payoff_minor"], 1_000_000)
        snapshot = json.dumps(s["statements"])
        s = self.repay(s, "pay", 1_000_000, "2026-10-25T23:59:59")
        s = advance(s, at("2026-10-26T00:00:00"))
        self.assertEqual(view(s)["full_payoff_minor"], 0)
        self.assertEqual(view(s)["minimum_due_minor"], 0)
        self.assertEqual(json.dumps(s["statements"]), snapshot)

    def test_examples_two_three_grace_loss_not_retroactive_minimum(self):
        for second, expected in ((False, 24855), (True, 28011)):
            with self.subTest(second=second):
                s = self.spend(self.facility(), "buy", 1_000_000, "2026-09-30T10:00:00")
                s = self.repay(s, "pay", 50_000, "2026-10-10T10:00:00")
                if second:
                    s = self.spend(s, "buy2", 200_000, "2026-10-10T11:00:00")
                s = advance(s, at("2026-10-26T00:00:00"))
                self.assertEqual(view(s)["interest_minor"], expected)
                self.assertEqual(view(s)["minimum_due_minor"], 0)
                self.assertEqual(view(s)["overdue_minor"], 0)
                self.assertFalse(view(s)["grace"])

    def test_example_four_allocation_and_grace_payoff(self):
        s = self.spend(self.facility(), "buy", 1_000_000, "2026-09-30T10:00:00")
        s = self.spend(s, "transfer", 500_000, "2026-09-30T11:00:00", "transfer")
        s = advance(s, at("2026-10-01T00:00:00"))
        self.assertEqual(view(s)["minimum_due_minor"], 120658)
        self.assertEqual(view(s)["grace_payoff_minor"], 1045658)
        s = self.repay(s, "pay", 1045658, "2026-10-01T10:00:00")
        self.assertEqual(view(s)["principal_minor"], 500_000)
        self.assertEqual(s["operations"]["buy"]["principal_minor"], 0)

    def test_example_five_refund_clears_minimum_and_surplus_after_payoff(self):
        s = self.spend(self.facility(), "buy", 1_000_000, "2026-09-30T10:00:00")
        s = execute(
            s,
            {"type": "refund", "operation_id": "r1", "original_operation_id": "buy", "amount_minor": 200_000},
            at("2026-10-02T10:00:00"),
        )
        self.assertEqual(view(s)["principal_minor"], 800_000)
        self.assertEqual(view(s)["minimum_due_minor"], 0)
        self.assertEqual(view(s)["grace_payoff_minor"], 800_000)
        s = self.repay(s, "pay", 800_000, "2026-10-03T10:00:00")
        s = execute(
            s,
            {"type": "refund", "operation_id": "r2", "original_operation_id": "buy", "amount_minor": 200_000},
            at("2026-10-04T10:00:00"),
        )
        self.assertEqual(s["entries"][-1]["surplus_minor"], 200_000)
        self.assertEqual(view(s)["full_payoff_minor"], 0)

    def test_increase_only_new_capacity_cools_freeze_release_close(self):
        s = advance(self.facility(), at("2026-09-02T00:00:00"))
        s = execute(s, {"type": "increase", "limit_minor": 21_000_000}, at("2026-09-02T00:00:00"))
        self.assertEqual(view(s)["available_minor"], 10_000_000)
        s = advance(s, at("2026-09-03T23:59:59"))
        self.assertEqual(view(s)["available_minor"], 10_000_000)
        s = advance(s, at("2026-09-04T00:00:00"))
        self.assertEqual(view(s)["available_minor"], 21_000_000)
        s = execute(
            s,
            {"type": "reserve", "operation_id": "r", "amount_minor": 100, "operation_kind": "purchase"},
            at("2026-09-04T00:00:00"),
        )
        s = execute(s, {"type": "freeze"}, at("2026-09-04T00:00:00"))
        self.assertEqual(view(s)["available_minor"], 0)
        with self.assertRaisesRegex(CreditError, "spending_blocked"):
            execute(s, {"type": "settle", "operation_id": "r"}, at("2026-09-04T00:00:00"))
        with self.assertRaisesRegex(CreditError, "outstanding"):
            execute(s, {"type": "close"}, at("2026-09-04T00:00:00"))
        s = execute(s, {"type": "release", "operation_id": "r"}, at("2026-09-04T00:00:00"))
        s = execute(s, {"type": "unfreeze"}, at("2026-09-04T00:00:00"))
        s = execute(s, {"type": "close"}, at("2026-09-04T00:00:00"))
        self.assertEqual(view(s)["status"], "closed")

    def test_reserved_capacity_is_rechecked_after_interest_posting(self):
        s = self.spend(self.facility(), "cash", 9_000_000, "2026-09-30T10:00:00", "cash")
        s = execute(
            s,
            {"type": "reserve", "operation_id": "pending", "amount_minor": 700_000, "operation_kind": "purchase"},
            at("2026-09-30T10:00:00"),
        )
        self.assertEqual(view(s)["available_minor"], 0)
        with self.assertRaisesRegex(CreditError, "insufficient_credit"):
            execute(s, {"type": "settle", "operation_id": "pending"}, at("2026-10-01T00:00:00"))

    def test_deadline_overdue_and_refund_history_survives(self):
        s = self.spend(self.facility(), "buy", 1_000_000, "2026-09-30T10:00:00")
        s = advance(s, at("2026-10-26T00:00:00"))
        self.assertEqual(view(s)["overdue_minor"], 50_000)
        self.assertEqual(view(s)["available_minor"], 0)
        before = json.loads(json.dumps(s["entries"]))
        s = execute(
            s,
            {"type": "refund", "operation_id": "r", "original_operation_id": "buy", "amount_minor": 200_000},
            at("2026-10-26T00:00:00"),
        )
        self.assertEqual(view(s)["overdue_minor"], 0)
        self.assertEqual(s["entries"][: len(before)], before)
        self.assertGreater(view(s)["interest_minor"], 0)

    def test_large_clock_jump_equals_daily_steps_and_json_roundtrip(self):
        s = self.spend(self.facility(), "cash", 1_000_000, "2026-09-30T10:00:00", "cash")
        jump = advance(s, at("2027-03-02T00:00:00"))
        day = at("2026-10-01T00:00:00")
        while day <= at("2027-03-02T00:00:00"):
            s = advance(json.loads(json.dumps(s)), day)
            day += timedelta(days=1)
        self.assertEqual(jump, s)

    def test_leap_year_daily_interest_and_full_payoff(self):
        s = new_facility(1_000_000, at("2024-02-28T00:00:00"))
        s = execute(s, {"type": "accept"}, at("2024-02-28T00:00:00"))
        s = self.spend(s, "cash", 100_000, "2024-02-28T10:00:00", "cash")
        s = advance(s, at("2024-03-01T00:00:00"))
        self.assertEqual(view(s)["interest_minor"], 262)
        self.assertEqual(view(s)["full_payoff_minor"], 133262)
        s = self.repay(s, "all", 133262, "2024-03-01T10:00:00")
        self.assertEqual(view(s)["full_payoff_minor"], 0)
        s = advance(s, at("2024-04-01T00:00:00"))
        self.assertEqual(view(s)["full_payoff_minor"], 0)

    def test_partial_repayment_never_silently_loses_unposted_interest(self):
        s = self.spend(self.facility(), "cash", 100_000, "2026-09-20T10:00:00", "cash")
        s = self.repay(s, "posted", 133_000, "2026-09-21T10:00:00")
        self.assertEqual(view(s)["full_payoff_minor"], 132)
        s = self.repay(s, "remainder", 132, "2026-09-21T10:00:00")
        self.assertEqual(view(s)["full_payoff_minor"], 0)

    def test_payment_can_partially_pay_interest_after_principal_is_closed(self):
        s = self.spend(self.facility(), "cash", 100_000, "2026-09-20T10:00:00", "cash")
        s = self.repay(s, "posted", 133_000, "2026-09-21T10:00:00")
        # A valid payment below the full payoff must not be lost or rejected
        # merely because the residual ordinary interest was not yet posted.
        s = self.repay(s, "part-interest", 100, "2026-09-21T10:00:00")
        self.assertEqual(view(s)["full_payoff_minor"], 32)
        self.assertEqual(view(s)["interest_minor"], 32)

    def test_minimum_is_not_double_counted_next_month(self):
        s = self.spend(self.facility(), "buy", 1_000_000, "2026-09-30T10:00:00")
        s = advance(s, at("2026-11-01T00:00:00"))
        # Existing 500 remains overdue; another 500 of principal is newly due.
        principals = [o for o in s["obligations"] if o["kind"] == "principal"]
        self.assertEqual([o["amount_minor"] for o in principals], [50_000, 50_000])
        self.assertEqual(sum(o["remaining_minor"] for o in principals), 100_000)
        self.assertEqual(view(s)["overdue_minor"], 50_000)

    def test_refund_and_repayment_duplicate_conflict_and_limits(self):
        s = self.spend(self.facility(), "buy", 100_000, "2026-09-30T10:00:00")
        cmd = {"type": "refund", "operation_id": "r", "original_operation_id": "buy", "amount_minor": 40_000}
        s = execute(s, cmd, at("2026-09-30T10:00:00"))
        self.assertEqual(execute(s, cmd, at("2026-09-30T10:00:00")), s)
        with self.assertRaisesRegex(CreditError, "operation_conflict"):
            execute(s, {**cmd, "amount_minor": 41_000}, at("2026-09-30T10:00:00"))
        with self.assertRaisesRegex(CreditError, "refund_exceeds_original"):
            execute(s, {**cmd, "operation_id": "r2", "amount_minor": 61_000}, at("2026-09-30T10:00:00"))
        with self.assertRaisesRegex(CreditError, "repayment_exceeds_payoff"):
            self.repay(s, "too-much", 60_001, "2026-09-30T10:00:00")

    def test_cooling_boundaries_and_zero_pause(self):
        for limit, hours in ((4_999_999, 0), (5_000_000, 4), (20_000_000, 4), (20_000_001, 48)):
            with self.subTest(limit=limit):
                start = at("2026-09-01T00:00:00")
                s = execute(new_facility(limit, start), {"type": "accept"}, start)
                if hours:
                    self.assertEqual(
                        view(advance(s, start + timedelta(hours=hours, microseconds=-1)))["available_minor"], 0
                    )
                self.assertEqual(view(advance(s, start + timedelta(hours=hours)))["available_minor"], limit)

    def test_command_errors_are_credit_errors_and_failed_input_unchanged(self):
        s = self.facility()
        encoded = json.dumps(s)
        with self.assertRaises(CreditError):
            execute(s, {"type": "reserve"}, at("2026-09-02T00:00:00"))
        self.assertEqual(json.dumps(s), encoded)
        with self.assertRaises(CreditError):
            execute(
                s,
                {"type": "reserve", "operation_id": "", "operation_kind": "purchase", "amount_minor": 1},
                at("2026-09-02T00:00:00"),
            )

    def test_rounding_residual_never_creates_negative_payoff(self):
        # 15.25 roubles, 36% / 366, 26 days = exactly 39 kopecks.
        # Repay overdue minimum, new non-grace purchase accrues exactly 1.5
        # kopecks per day. Monthly posting rounds 4.5 -> 5, not negative debt.
        s = execute(new_facility(1_000_000, at("2024-01-01T00:00:00")), {"type": "accept"}, at("2024-01-01T00:00:00"))
        s = self.spend(s, "old", 100_000, "2024-01-31T10:00:00")
        s = self.repay(s, "minimum", 50_000, "2024-02-25T10:00:00")
        s = advance(s, at("2024-02-26T00:00:00"))
        s = self.spend(s, "small", 1525, "2024-02-27T10:00:00")
        s = advance(s, at("2024-03-01T00:00:00"))
        s = self.repay(s, "all", view(s)["full_payoff_minor"], "2024-03-01T10:00:00")
        self.assertEqual(view(s)["full_payoff_minor"], 0)
        self.assertEqual(view(s)["principal_minor"], 0)

    def test_principal_fees_and_interest_above_limit_are_not_truncated(self):
        s = execute(new_facility(133_000, at("2026-09-01T00:00:00")), {"type": "accept"}, at("2026-09-01T00:00:00"))
        s = self.spend(s, "cash", 100_000, "2026-09-01T10:00:00", "cash")
        self.assertEqual(view(s)["available_minor"], 0)
        s = advance(s, at("2026-10-01T00:00:00"))
        self.assertEqual(view(s)["principal_minor"], 100_000)
        self.assertEqual(view(s)["fees_minor"], 33_000)
        self.assertEqual(view(s)["interest_minor"], 3945)
        self.assertGreater(view(s)["full_payoff_minor"], 133_000)
        self.assertEqual(view(s)["available_minor"], 0)

    def test_full_payment_restores_grace_only_for_new_purchases(self):
        s = self.spend(self.facility(), "old", 100_000, "2026-09-30T10:00:00")
        s = advance(s, at("2026-10-26T00:00:00"))
        self.assertFalse(view(s)["grace"])
        s = self.repay(s, "full", view(s)["full_payoff_minor"], "2026-10-26T10:00:00")
        self.assertTrue(view(s)["grace"])
        self.assertEqual(view(s)["overdue_minor"], 0)
        s = self.spend(s, "new", 200_000, "2026-10-26T11:00:00")
        s = advance(s, at("2026-11-01T00:00:00"))
        self.assertTrue(s["operations"]["new"]["conditional"])
        self.assertFalse(s["operations"]["old"]["conditional"])
        self.assertEqual(view(s)["interest_minor"], 0)

    def test_early_paid_statement_preserves_later_purchase_grace(self):
        s = self.spend(self.facility(), "old", 100_000, "2026-09-30T10:00:00")
        s = self.spend(s, "new", 200_000, "2026-10-10T10:00:00")
        s = self.repay(s, "oldpay", 100_000, "2026-10-11T10:00:00")
        s = advance(s, at("2026-10-26T00:00:00"))
        self.assertTrue(view(s)["grace"])
        self.assertEqual(view(s)["interest_minor"], 0)
        self.assertEqual(view(s)["principal_minor"], 200_000)

    def test_exact_deadline_payment_is_late_and_repayment_does_not_erase_history(self):
        s = self.spend(self.facility(), "old", 100_000, "2026-09-30T10:00:00")
        s = self.repay(s, "late", 100_000, "2026-10-26T00:00:00")
        self.assertFalse(view(s)["grace"])
        self.assertTrue(any(e["kind"] == "overdue" for e in s["entries"]))
        self.assertGreater(view(s)["full_payoff_minor"], 0)

    def test_cancelled_reserve_never_generates_debt_or_fee(self):
        s = advance(self.facility(), at("2026-09-30T10:00:00"))
        s = execute(
            s,
            {"type": "reserve", "operation_id": "cash", "operation_kind": "cash", "amount_minor": 100_000},
            at("2026-09-30T10:00:00"),
        )
        s = execute(s, {"type": "release", "operation_id": "cash"}, at("2026-09-30T10:00:00"))
        s = advance(s, at("2026-11-01T00:00:00"))
        self.assertEqual(view(s)["full_payoff_minor"], 0)
        self.assertEqual(view(s)["reserved_minor"], 0)
        with self.assertRaisesRegex(CreditError, "invalid_operation_state"):
            execute(s, {"type": "settle", "operation_id": "cash"}, at("2026-11-01T00:00:00"))

    def test_cooling_reservation_fee_settlement_and_input_preservation(self):
        original = new_facility(10_000_000, at("2026-09-01T00:00:00"))
        s = execute(original, {"type": "accept"}, at("2026-09-01T00:00:00"))
        self.assertEqual(view(s)["available_minor"], 0)
        s = advance(s, at("2026-09-01T04:00:00"))
        self.assertEqual(view(s)["available_minor"], 10_000_000)
        s = execute(
            s,
            {"type": "reserve", "operation_id": "a", "amount_minor": 1_000_000, "operation_kind": "transfer"},
            at("2026-09-01T04:00:00"),
        )
        self.assertEqual(view(s)["reserved_minor"], 1_060_000)
        s = execute(s, {"type": "settle", "operation_id": "a"}, at("2026-09-01T04:00:00"))
        self.assertEqual(view(s)["principal_minor"], 1_000_000)
        self.assertEqual(view(s)["available_minor"], 8_940_000)
        self.assertEqual(view(original)["status"], "offered")
        self.assertEqual(execute(s, {"type": "settle", "operation_id": "a"}, at("2026-09-01T04:00:00")), s)
        json.dumps(s)
