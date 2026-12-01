import unittest
from copy import deepcopy
from datetime import datetime, timedelta

import numpy as np

from scripts.phase4.event_policy_projector import FEATURE_NAMES, project
from scripts.phase4.event_prefix_v2 import PREFIX_FEATURE_NAMES, project_prefix


class PrefixTests(unittest.TestCase):
    def candidate(self, **updates):
        candidate = dict(
            owner_id="owner",
            account_id="cash",
            instruction_id="candidate",
            at="2026-02-01T12:00:00+03:00",
            sequence=100,
            amount_minor=500,
            available_minor=None,
            operation_kind="transfer",
            recipient_id="shop",
            recipient_new=None,
            device_changed=False,
        )
        candidate.update(updates)
        return candidate

    def encode(self, history, candidate=None, **context):
        return project_prefix(
            history,
            candidate or self.candidate(),
            owned_recipient_ids=context.get("owned_recipient_ids", {"own"}),
            credit_account_ids=context.get("credit_account_ids", {"card"}),
        )

    def values(self, result):
        return dict(zip(PREFIX_FEATURE_NAMES, result, strict=True))

    def event(self, sequence, kind="attempt", seconds_before=60, **updates):
        event = dict(
            owner_id="owner",
            account_id="cash",
            instruction_id=f"past-{sequence}",
            at=(datetime.fromisoformat(self.candidate()["at"]) - timedelta(seconds=seconds_before)).isoformat(),
            sequence=sequence,
            kind=kind,
            amount_minor=10,
            payload=dict(operation_kind="transfer", recipient_id="shop", device_changed=False),
        )
        event.update(updates)
        return event

    def test_empty_prefix_preserves_aggregates_and_marks_padding(self):
        candidate = self.candidate()
        result = self.encode([], candidate)
        self.assertEqual(result.shape, (179,))
        self.assertEqual(result.dtype, np.float64)
        self.assertEqual(len(set(PREFIX_FEATURE_NAMES)), 179)
        self.assertEqual(PREFIX_FEATURE_NAMES[:27], FEATURE_NAMES)
        expected = np.array(list(project([], candidate).values()), dtype=np.float64)
        np.testing.assert_array_equal(result[:27], expected)
        fields = self.values(result)
        for slot in range(8):
            self.assertEqual(fields[f"payment_{slot}_present"], 0)
            self.assertTrue(np.isnan(fields[f"payment_{slot}_log_amount"]))
            self.assertEqual(fields[f"payment_{slot}_gap_missing"], 1)
            self.assertEqual(fields[f"payment_{slot}_account_missing"], 1)
            self.assertEqual(fields[f"payment_{slot}_recipient_missing"], 1)
            self.assertEqual(fields[f"payment_{slot}_device_missing"], 1)
            self.assertEqual(fields[f"payment_{slot}_pending"], 0)
        for slot in range(4):
            self.assertEqual(fields[f"inflow_{slot}_present"], 0)
            self.assertTrue(np.isnan(fields[f"inflow_{slot}_log_age_seconds"]))
            self.assertEqual(fields[f"inflow_{slot}_source_missing"], 1)

    def test_payment_slots_are_newest_first_with_gap_and_public_missingness(self):
        history = [
            self.event(1, seconds_before=120, payload={}),
            self.event(2, account_id="card", amount_minor=20, payload=dict(recipient_id="shop", device_changed=True)),
        ]
        result = self.encode(history)
        np.testing.assert_array_equal(result[:27], np.array(list(project(history, self.candidate()).values()), float))
        fields = self.values(result)
        self.assertEqual(fields["payment_0_present"], 1)
        self.assertAlmostEqual(fields["payment_0_log_amount"], 3.044522437723423)
        self.assertAlmostEqual(fields["payment_0_log_age_seconds"], 4.110873864173311)
        self.assertAlmostEqual(fields["payment_0_log_previous_gap_seconds"], 4.110873864173311)
        self.assertEqual(fields["payment_0_gap_missing"], 0)
        self.assertEqual(fields["payment_0_credit_account"], 1)
        self.assertEqual(fields["payment_0_same_recipient"], 1)
        self.assertEqual(fields["payment_0_device_changed"], 1)
        self.assertEqual(fields["payment_0_pending"], 1)
        self.assertAlmostEqual(fields["payment_1_log_amount"], 2.3978952727983707)
        self.assertEqual(fields["payment_1_credit_account"], 0)
        self.assertTrue(np.isnan(fields["payment_1_log_previous_gap_seconds"]))
        self.assertEqual(fields["payment_1_gap_missing"], 1)
        self.assertTrue(np.isnan(fields["payment_1_same_recipient"]))
        self.assertEqual(fields["payment_1_recipient_missing"], 1)
        self.assertTrue(np.isnan(fields["payment_1_device_changed"]))
        self.assertEqual(fields["payment_1_device_missing"], 1)
        self.assertEqual(fields["payment_2_present"], 0)

    def test_outcomes_follow_only_observed_same_account_instruction_lifecycle(self):
        attempt = self.event(1, seconds_before=300, instruction_id="shared")
        reserve = self.event(2, "reserve", 240, instruction_id="shared")
        release = self.event(3, "release", 180, instruction_id="shared")
        decline = self.event(4, "decline", 120, instruction_id="shared")
        for history, expected in [
            ([attempt], "pending"),
            ([attempt, reserve], "pending"),
            ([attempt, reserve, release], "released"),
            ([attempt, reserve, release, decline], "declined"),
        ]:
            fields = self.values(self.encode(history))
            for outcome in ("settled", "declined", "released", "pending"):
                self.assertEqual(fields[f"payment_0_{outcome}"], int(outcome == expected))
        card_attempt = self.event(2, seconds_before=240, account_id="card", instruction_id="shared")
        settled = self.event(3, "settle", 180, instruction_id="shared")
        fields = self.values(self.encode([attempt, card_attempt, settled]))
        self.assertEqual(fields["payment_0_pending"], 1)
        self.assertEqual(fields["payment_1_settled"], 1)
        future = dict(settled, at=self.candidate()["at"], sequence=100, kind="decline")
        np.testing.assert_array_equal(
            self.encode([attempt, card_attempt, settled]), self.encode([attempt, card_attempt, settled, future])
        )

    def test_impossible_linked_lifecycle_is_rejected(self):
        attempt = self.event(1, seconds_before=300, instruction_id="linked")
        for kinds in [
            ("attempt",),
            ("release",),
            ("settle", "decline"),
            ("reserve", "reserve"),
            ("reserve", "release", "settle"),
        ]:
            with self.subTest(kinds=kinds), self.assertRaisesRegex(ValueError, "invalid_attempt_lifecycle"):
                history = [attempt] + [
                    self.event(index + 2, kind, 240 - index * 30, instruction_id="linked")
                    for index, kind in enumerate(kinds)
                ]
                self.encode(history)

    def test_only_public_credit_self_transfer_is_removed_and_does_not_shorten_gap(self):
        history = [
            self.event(1, seconds_before=240),
            self.event(
                2, seconds_before=180, account_id="card", payload=dict(operation_kind="transfer", recipient_id="own")
            ),
            self.event(
                3, seconds_before=60, account_id="card", payload=dict(operation_kind="purchase", recipient_id="own")
            ),
        ]
        fields = self.values(self.encode(history))
        self.assertEqual(fields["attempt_count_24h"], 3)  # Original aggregate is unchanged.
        self.assertAlmostEqual(fields["payment_0_log_previous_gap_seconds"], 5.198497031265826)
        self.assertEqual(fields["payment_1_present"], 1)
        self.assertEqual(fields["payment_2_present"], 0)
        for account, payload in [
            ("cash", dict(operation_kind="transfer", recipient_id="own")),
            ("card", dict(operation_kind="transfer", recipient_id="external")),
            (None, dict(operation_kind="transfer", recipient_id="own")),
        ]:
            with self.subTest(account=account, payload=payload):
                result = self.values(self.encode([self.event(1, account_id=account, payload=payload)]))
                self.assertEqual(result["payment_0_present"], 1)
                self.assertEqual(result["payment_0_account_missing"], int(account is None))
                if account is None:
                    self.assertTrue(np.isnan(result["payment_0_credit_account"]))

    def test_inflows_keep_typed_order_and_distinguish_missing_from_explicit_unknown(self):
        history = [
            self.event(1, "cash_inflow", 300, payload=dict(inflow_type="bank_credit")),
            self.event(2, "cash_inflow", 240, payload=dict(inflow_type="salary")),
            self.event(3, "cash_inflow", 180, payload=dict(inflow_type="own_topup")),
            self.event(4, "cash_inflow", 120, payload=dict(inflow_type="unknown")),
            self.event(5, "cash_inflow", 60, payload={}),
        ]
        fields = self.values(self.encode(history))
        self.assertEqual(fields["inflow_0_present"], 1)
        self.assertAlmostEqual(fields["inflow_0_log_age_seconds"], 4.110873864173311)
        self.assertEqual(fields["inflow_0_source_missing"], 1)
        self.assertEqual(fields["inflow_0_unknown"], 0)
        self.assertEqual(fields["inflow_1_unknown"], 1)
        self.assertEqual(fields["inflow_1_source_missing"], 0)
        self.assertEqual(fields["inflow_2_own_topup"], 1)
        self.assertEqual(fields["inflow_3_salary"], 1)
        self.assertEqual(sum(fields[f"inflow_{slot}_bank_credit"] for slot in range(4)), 0)
        other = self.values(self.encode([self.event(1, "cash_inflow", payload=dict(inflow_type="other"))]))
        self.assertEqual(other["inflow_0_unknown"], 1)  # Public residual bucket, known source metadata.
        self.assertEqual(other["inflow_0_source_missing"], 0)

    def test_cutoff_window_owner_scope_and_equivalent_timezones(self):
        history = [
            self.event(1, seconds_before=30 * 86400 + 1),
            self.event(2, seconds_before=30 * 86400),
            self.event(3, seconds_before=60, owner_id="other"),
            self.event(99, seconds_before=0),
        ]
        fields = self.values(self.encode(history))
        self.assertEqual(fields["payment_0_log_age_seconds"], 0)
        self.assertEqual(fields["payment_1_gap_missing"], 1)
        self.assertEqual(fields["payment_2_present"], 0)
        np.testing.assert_array_equal(
            self.encode(history), self.encode(history, self.candidate(at="2026-02-01T09:00:00+00:00"))
        )
        current = self.event(100, seconds_before=0, payload=dict(device_changed=True, hidden_truth=True))
        future = self.event(101, "settle", -1, amount_minor=10000)
        np.testing.assert_array_equal(self.encode(history), self.encode(history + [current, future]))
        with self.assertRaisesRegex(ValueError, "journal_not_strictly_ordered"):
            self.encode(list(reversed(history)))
        with self.assertRaisesRegex(ValueError, "aware_timestamp_required"):
            self.encode([], self.candidate(at="2026-02-01T12:00:00"))

    def test_eight_attempt_limit_keeps_gap_to_previous_attempt_outside_slots(self):
        history = [self.event(index, seconds_before=110 - index * 10) for index in range(1, 11)]
        fields = self.values(self.encode(history))
        self.assertAlmostEqual(fields["payment_0_log_age_seconds"], 2.3978952727983707)
        self.assertAlmostEqual(fields["payment_7_log_age_seconds"], 4.394449154672439)
        self.assertEqual(fields["payment_7_gap_missing"], 0)
        self.assertAlmostEqual(fields["payment_7_log_previous_gap_seconds"], 2.3978952727983707)

    def test_consistent_identifier_rename_and_private_metadata_leave_features_unchanged(self):
        history = [
            self.event(1, seconds_before=180, account_id="card"),
            self.event(2, "settle", 120, account_id="card", instruction_id="past-1"),
            self.event(3, "cash_inflow", 60, payload=dict(inflow_type="salary")),
        ]
        candidate = self.candidate()
        before = self.encode(history, candidate)
        renamed_history, renamed_candidate = deepcopy(history), dict(candidate)
        rename = {
            "owner": "opaque-o",
            "card": "opaque-a",
            "cash": "opaque-b",
            "shop": "opaque-r",
            "past-1": "opaque-i",
            "past-2": "opaque-j",
            "past-3": "opaque-k",
            "candidate": "opaque-c",
        }
        for row in renamed_history + [renamed_candidate]:
            for field in ("owner_id", "account_id", "instruction_id", "recipient_id"):
                if field in row:
                    row[field] = rename.get(row[field], row[field])
            if "recipient_id" in row.get("payload", {}):
                row["payload"]["recipient_id"] = rename[row["payload"]["recipient_id"]]
            row.update(hidden_truth=True, case=983, scenario="private", assessed=False)
        after = self.encode(renamed_history, renamed_candidate, credit_account_ids={"opaque-a"})
        np.testing.assert_array_equal(before, after)

    def test_prefix_can_separate_public_histories_with_equal_aggregate_features(self):
        history = [self.event(1, seconds_before=120, amount_minor=10), self.event(2, amount_minor=20)]
        changed = [dict(history[0], amount_minor=20), dict(history[1], amount_minor=10)]
        before, after = self.encode(history), self.encode(changed)
        np.testing.assert_array_equal(before[:27], after[:27])
        self.assertNotEqual(self.values(before)["payment_0_log_amount"], self.values(after)["payment_0_log_amount"])

    def test_invalid_public_metadata_is_rejected_instead_of_coerced(self):
        for payload in [dict(device_changed=1), dict(device_changed="False")]:
            with self.subTest(payload=payload), self.assertRaisesRegex(ValueError, "nullable_bool_required"):
                self.encode([self.event(1, payload=payload)])
        with self.assertRaisesRegex(ValueError, "invalid_inflow_type"):
            self.encode([self.event(1, "cash_inflow", payload=dict(inflow_type="private_fraud"))])
        for context in [
            dict(credit_account_ids="card"),
            dict(owned_recipient_ids="own"),
            dict(credit_account_ids={None}),
        ]:
            with self.subTest(context=context), self.assertRaisesRegex(ValueError, "public_id_collection_required"):
                self.encode([], **context)

    def test_iterable_inputs_are_consumed_once_and_inputs_are_not_mutated(self):
        history = [
            self.event(1, account_id="card"),
            self.event(2, "cash_inflow", 30, payload=dict(inflow_type="bank_credit")),
        ]
        candidate = self.candidate()
        original_history, original_candidate = deepcopy(history), dict(candidate)
        expected = self.encode(history, candidate)
        actual = self.encode(
            iter(history), candidate, owned_recipient_ids=iter(["own"]), credit_account_ids=iter(["card"])
        )
        np.testing.assert_array_equal(actual, expected)
        self.assertEqual(history, original_history)
        self.assertEqual(candidate, original_candidate)


if __name__ == "__main__":
    unittest.main()
