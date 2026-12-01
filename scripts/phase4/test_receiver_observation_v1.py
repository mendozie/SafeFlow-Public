"""Literal public-interface examples for receiver observations."""

import unittest
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

from scripts.phase4.receiver_observation_v1 import (
    FEATURE_NAMES,
    ObservationCutoff,
    ReceiverSourceSnapshot,
    SettledTransferObservation,
    project_receiver_observations,
)

NOW = datetime(2026, 10, 3, 12, tzinfo=timezone.utc)


@dataclass(frozen=True, slots=True)
class PrivateTransfer(SettledTransferObservation):
    fraud: bool = False


@dataclass(frozen=True, slots=True)
class PrivateCutoff(ObservationCutoff):
    case_id: str = "private-case"


@dataclass(frozen=True, slots=True)
class PrivateSource(ReceiverSourceSnapshot):
    role: str = "private-role"


class PrivateIdentifier(str):
    def __new__(cls, value):
        result = super().__new__(cls, value)
        result.private_matches = True
        return result

    def __eq__(self, other):
        return self.private_matches and super().__eq__(other)

    def __ne__(self, other):
        return not self == other

    __hash__ = str.__hash__


class ReflectedVisibility:
    def __init__(self):
        self.private_mode = "none"

    def __eq__(self, other):
        return self.private_mode == other

    def __ne__(self, other):
        return not self == other


class PrivateDateTime(datetime):
    def astimezone(self, tz=None):
        return self

    def __le__(self, other):
        return self.private_included and super().__le__(other)


class MutableOffsetTimezone(tzinfo):
    def __init__(self):
        self.offset = timedelta(0)

    def utcoffset(self, dt):
        return self.offset

    def dst(self, dt):
        return timedelta(0)


class ReceiverObservationTests(unittest.TestCase):
    def cutoff(self):
        return ObservationCutoff(NOW, 100)

    def source(self, **updates):
        values = dict(source_id="ledger", observing_bank_id="bank", receiver_account_id="receiver", as_of=self.cutoff())
        values.update(updates)
        return ReceiverSourceSnapshot(**values)

    def transfer(self, key, *, minutes=10, **updates):
        values = dict(
            event_id=key,
            instruction_id="instruction-" + key,
            sender_account_id="alice",
            receiver_account_id="receiver",
            amount_minor=100,
            occurred_at=NOW - timedelta(minutes=minutes),
            observed_at=NOW - timedelta(minutes=minutes),
            ingestion_sequence=1,
            source_id="ledger",
            observing_bank_id="bank",
        )
        values.update(updates)
        return SettledTransferObservation(**values)

    def project(self, records, **updates):
        values = dict(
            receiver_account_id="receiver",
            candidate_instruction_id="candidate",
            cutoff=self.cutoff(),
            source=self.source(),
        )
        values.update(updates)
        return project_receiver_observations(records, **values)

    def test_two_prior_payments_are_a_bank_observed_incoming_lower_bound(self):
        result = self.project([self.transfer("a", amount_minor=150), self.transfer("b", amount_minor=250)])
        self.assertEqual(result["incoming_observed_count_1h"], 2)
        self.assertEqual(result["incoming_observed_minor_1h"], 400)

    def test_as_of_projection_excludes_late_future_and_candidate_but_orders_equal_times(self):
        rows = [
            self.transfer("prior", amount_minor=150),
            self.transfer("late", observed_at=NOW + timedelta(seconds=1)),
            self.transfer("future", occurred_at=NOW + timedelta(seconds=1), observed_at=NOW + timedelta(seconds=1)),
            self.transfer("current", instruction_id="candidate"),
            self.transfer("tie-before", minutes=0, ingestion_sequence=99, amount_minor=250),
            self.transfer("tie-equal", minutes=0, ingestion_sequence=100),
            self.transfer("tie-after", minutes=0, ingestion_sequence=101),
        ]
        result = self.project(rows)
        self.assertEqual(result["incoming_observed_count_1h"], 2)
        self.assertEqual(result["incoming_observed_minor_1h"], 400)

    def test_partial_source_and_foreign_receiver_do_not_turn_missing_history_into_zero(self):
        result = self.project([self.transfer("a", amount_minor=150)])
        self.assertIsNone(result["incoming_total_minor_1h"])
        self.assertIsNone(result["outgoing_observed_minor_1h"])
        self.assertEqual(result["incoming_complete_1h"], 0)
        empty = self.project([])
        self.assertEqual(empty["incoming_observed_minor_1h"], 0)
        self.assertIsNone(empty["incoming_total_minor_1h"])
        complete = self.project(
            [],
            source=self.source(
                coverage_from=NOW - timedelta(days=30),
                incoming_complete=True,
                onward_visibility="bank_account",
                onward_complete=True,
                receiver_bank_id="bank",
            ),
        )
        self.assertEqual(complete["incoming_total_minor_1h"], 0)
        self.assertEqual(complete["outgoing_total_minor_1h"], 0)
        self.assertEqual(complete["outgoing_complete_1h"], 1)

    def test_source_readiness_rejects_invalid_times_money_visibility_and_revisions(self):
        for changes, message in [
            ({"occurred_at": NOW.replace(tzinfo=None)}, "timezone_aware"),
            ({"observed_at": NOW.replace(tzinfo=None)}, "timezone_aware"),
            ({"observed_at": NOW - timedelta(days=1)}, "observation_precedes_settlement"),
            ({"amount_minor": 0}, "positive_minor_units"),
            ({"amount_minor": True}, "positive_minor_units"),
            ({"amount_minor": 1.5}, "positive_minor_units"),
            ({"event_id": ""}, "nonempty_identifier"),
            ({"receiver_account_id": ""}, "nonempty_identifier"),
            ({"ingestion_sequence": -1}, "nonnegative_sequence"),
            ({"revision": 1}, "unsupported_revision"),
        ]:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                self.transfer("a", **changes)
        with self.assertRaisesRegex(ValueError, "bank_visibility_mismatch"):
            self.source(onward_visibility="bank_account", receiver_bank_id="foreign")
        with self.assertRaisesRegex(ValueError, "unsupported_mutable_source"):
            self.source(immutable_settlements=False)

    def test_duplicate_receipts_are_idempotent_and_conflicts_require_source_repair(self):
        original = self.transfer("a", amount_minor=150)
        result = self.project([original, original])
        self.assertEqual(result["incoming_observed_count_1h"], 1)
        self.assertEqual(result["incoming_observed_minor_1h"], 150)
        with self.assertRaisesRegex(ValueError, "conflicting_event"):
            self.project([original, replace(original, amount_minor=250)])
        with self.assertRaisesRegex(ValueError, "repeated_instruction"):
            self.project([original, replace(original, event_id="other-event")])
        late_change = replace(original, observed_at=NOW + timedelta(seconds=1), amount_minor=250)
        self.assertEqual(self.project([original, late_change]), self.project([original]))
        next_cutoff = ObservationCutoff(NOW + timedelta(seconds=2), 100)
        with self.assertRaisesRegex(ValueError, "conflicting_event"):
            self.project([original, late_change], cutoff=next_cutoff, source=self.source(as_of=next_cutoff))

    def test_projection_requires_matching_as_of_source_and_explicit_onward_visibility(self):
        for source, records, message in [
            (None, [self.transfer("a")], "source_required"),
            (self.source(receiver_account_id="other"), [], "source_receiver_mismatch"),
            (self.source(as_of=ObservationCutoff(NOW + timedelta(seconds=1), 100)), [], "future_source_snapshot"),
            (self.source(), [self.transfer("a", source_id="other")], "record_source_mismatch"),
            (self.source(), [self.transfer("a", observing_bank_id="other")], "record_source_mismatch"),
            (
                self.source(),
                [self.transfer("a", sender_account_id="receiver", receiver_account_id="other")],
                "onward_record_without_visibility",
            ),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                self.project(records, source=source)

    def test_worked_windows_keep_amounts_and_distinct_counterparties_separate(self):
        source = self.source(
            coverage_from=NOW - timedelta(days=30),
            incoming_complete=True,
            onward_visibility="bank_account",
            onward_complete=True,
            receiver_bank_id="bank",
        )
        rows = [
            self.transfer("a", minutes=60, amount_minor=150),
            self.transfer("b", minutes=10, amount_minor=250),
            self.transfer("c", minutes=24 * 60, sender_account_id="bob", amount_minor=500),
            self.transfer("d", minutes=30 * 24 * 60, sender_account_id="charlie", amount_minor=1000),
            self.transfer("outside", minutes=30 * 24 * 60 + 1, amount_minor=9999),
            self.transfer("out", minutes=5, sender_account_id="receiver", receiver_account_id="shop", amount_minor=300),
        ]
        result = self.project(rows, source=source)
        for window, count, amount, distinct in (("1h", 2, 400, 1), ("24h", 3, 900, 2), ("30d", 4, 1900, 3)):
            with self.subTest(window=window):
                self.assertEqual(result[f"incoming_total_count_{window}"], count)
                self.assertEqual(result[f"incoming_total_minor_{window}"], amount)
                self.assertEqual(result[f"incoming_total_distinct_counterparties_{window}"], distinct)
                self.assertEqual(result[f"outgoing_total_minor_{window}"], 300)
        self.assertEqual(self.project(list(reversed(rows)), source=source), result)

    def test_coverage_start_and_stale_snapshot_limit_completeness(self):
        source = self.source(coverage_from=NOW - timedelta(hours=2), incoming_complete=True)
        result = self.project([], source=source)
        self.assertEqual(result["incoming_total_count_1h"], 0)
        self.assertIsNone(result["incoming_total_count_24h"])
        stale = replace(source, as_of=ObservationCutoff(NOW - timedelta(minutes=1), 100))
        stale_result = self.project([self.transfer("early"), self.transfer("not-in-snapshot", minutes=0)], source=stale)
        self.assertEqual(stale_result["incoming_observed_count_1h"], 1)
        self.assertIsNone(stale_result["incoming_total_count_1h"])

    def test_unknown_endpoint_preserves_lower_bounds_and_invalidates_affected_totals(self):
        source = self.source(
            coverage_from=NOW - timedelta(days=30),
            incoming_complete=True,
            onward_visibility="bank_account",
            onward_complete=True,
            receiver_bank_id="bank",
        )
        rows = [
            self.transfer("a", sender_account_id=None, amount_minor=150),
            self.transfer("unknown-receiver", receiver_account_id=None, amount_minor=250),
        ]
        result = self.project(rows, source=source)
        self.assertEqual(result["incoming_observed_minor_1h"], 150)
        self.assertEqual(result["incoming_counterparty_missing_count_1h"], 1)
        self.assertEqual(result["incoming_distinct_counterparties_lower_bound_1h"], 0)
        self.assertEqual(result["unresolved_receiver_count_1h"], 1)
        self.assertIsNone(result["incoming_total_minor_1h"])
        self.assertIsNone(result["outgoing_total_minor_1h"])
        incoming_known_target = self.project(rows[:1], source=source)
        self.assertEqual(incoming_known_target["incoming_total_minor_1h"], 150)
        self.assertIsNone(incoming_known_target["incoming_total_distinct_counterparties_1h"])

    def test_absent_source_and_unknown_candidate_have_missing_features(self):
        absent = self.project([], source=None)
        self.assertEqual(absent["source_available"], 0)
        self.assertIsNone(absent["incoming_observed_count_1h"])
        unknown = self.project([self.transfer("a")], receiver_account_id=None)
        self.assertEqual(unknown["receiver_missing"], 1)
        self.assertIsNone(unknown["incoming_observed_minor_1h"])

    def test_established_foreign_feed_can_expose_partial_onward_history(self):
        source = self.source(receiver_bank_id="foreign", onward_visibility="established_feed")
        row = self.transfer("out", sender_account_id="receiver", receiver_account_id="shop", amount_minor=350)
        result = self.project([row], source=source)
        self.assertEqual(result["outgoing_observed_minor_1h"], 350)
        self.assertEqual(result["outgoing_complete_1h"], 0)
        self.assertIsNone(result["outgoing_total_minor_1h"])

    def test_consistent_renaming_timezone_and_private_relabel_preserve_projection(self):
        rows = [self.transfer("a", amount_minor=150), self.transfer("b", sender_account_id="bob", amount_minor=250)]
        before = self.project(rows)
        renamed = [
            replace(
                row,
                event_id="r-" + row.event_id,
                instruction_id="r-" + row.instruction_id,
                sender_account_id="r-" + row.sender_account_id,
                receiver_account_id="r-receiver",
                source_id="r-ledger",
                observing_bank_id="r-bank",
            )
            for row in rows
        ]
        source = self.source(source_id="r-ledger", observing_bank_id="r-bank", receiver_account_id="r-receiver")
        self.assertEqual(
            self.project(
                renamed, source=source, receiver_account_id="r-receiver", candidate_instruction_id="r-candidate"
            ),
            before,
        )
        other_zone = timezone(timedelta(hours=3))
        zoned = [
            replace(
                row,
                occurred_at=row.occurred_at.astimezone(other_zone),
                observed_at=row.observed_at.astimezone(other_zone),
            )
            for row in rows
        ]
        self.assertEqual(self.project(zoned), before)
        private_fixture = [(rows[0], "lawful"), (rows[1], "fraud")]
        swapped_private_fixture = [(rows[0], "fraud"), (rows[1], "lawful")]
        self.assertEqual(
            self.project([row for row, _private in private_fixture]),
            self.project([row for row, _private in swapped_private_fixture]),
        )
        self.assertTrue(all(value is None or type(value) is int for value in before.values()))
        self.assertEqual(tuple(before), FEATURE_NAMES)
        self.assertEqual(len(before), 57)

    def test_input_types_exclude_truth_metadata_and_mutation(self):
        from dataclasses import FrozenInstanceError, asdict

        row = self.transfer("a")
        records = [row]
        original = tuple(records)
        self.project(iter(records))
        self.assertEqual(tuple(records), original)
        with self.assertRaises(TypeError):
            SettledTransferObservation(**asdict(row), fraud=True)
        with self.assertRaises(FrozenInstanceError):
            row.amount_minor = 999
        with self.assertRaisesRegex(ValueError, "typed_settled_transfer"):
            self.project([asdict(row)])

    def test_cutoff_and_source_flags_have_strict_public_types(self):
        for at, sequence in ((NOW.replace(tzinfo=None), 1), ("2026-10-03T12:00:00Z", 1), (NOW, True)):
            with self.subTest(at=at, sequence=sequence), self.assertRaises(ValueError):
                ObservationCutoff(at, sequence)
        for changes, message in (
            ({"as_of": NOW}, "typed_cutoff"),
            ({"coverage_from": NOW.replace(tzinfo=None)}, "timezone_aware"),
            ({"coverage_from": NOW + timedelta(seconds=1)}, "coverage_starts_after_snapshot"),
            ({"incoming_complete": 1}, "boolean_source_flags"),
            ({"incoming_complete": True}, "coverage_start_required"),
            ({"onward_visibility": "guessed"}, "unknown_onward_visibility"),
            ({"onward_complete": True}, "onward_completeness_requires_visibility"),
        ):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                self.source(**changes)

    def test_future_and_candidate_appends_preserve_every_saved_feature(self):
        prior = [self.transfer("a", amount_minor=150)]
        appended = prior + [
            self.transfer("late", observed_at=NOW + timedelta(seconds=1), receiver_account_id=None),
            self.transfer("future", occurred_at=NOW + timedelta(days=1), observed_at=NOW + timedelta(days=1)),
            self.transfer(
                "current", instruction_id="candidate", sender_account_id="receiver", receiver_account_id=None
            ),
        ]
        self.assertEqual(self.project(prior), self.project(appended))

    def test_extended_transfer_receipts_are_rejected_before_private_duplicate_equality(self):
        from dataclasses import asdict

        public = self.transfer("a", amount_minor=150)
        for receipts in (
            [PrivateTransfer(**asdict(public), fraud=False)],
            [PrivateTransfer(**asdict(public), fraud=True)],
            [PrivateTransfer(**asdict(public), fraud=False), PrivateTransfer(**asdict(public), fraud=True)],
            [public, PrivateTransfer(**asdict(public), fraud=True)],
        ):
            with self.subTest(receipts=receipts), self.assertRaisesRegex(ValueError, "typed_settled_transfer_required"):
                self.project(receipts)
        self.assertEqual(self.project([public, public])["incoming_observed_minor_1h"], 150)

    def test_extended_candidate_cutoff_is_rejected_before_completeness_comparison(self):
        complete = self.source(coverage_from=NOW - timedelta(days=30), incoming_complete=True)
        self.assertEqual(self.project([], source=complete)["incoming_complete_1h"], 1)
        for case_id in ("lawful-case", "fraud-case"):
            with self.subTest(case_id=case_id), self.assertRaisesRegex(ValueError, "typed_cutoff_required"):
                self.project([], cutoff=PrivateCutoff(NOW, 100, case_id=case_id), source=complete)

    def test_extended_source_cutoff_is_rejected_at_the_source_boundary(self):
        for case_id in ("lawful-case", "fraud-case"):
            with self.subTest(case_id=case_id), self.assertRaisesRegex(ValueError, "typed_cutoff_required"):
                self.source(
                    as_of=PrivateCutoff(NOW, 100, case_id=case_id),
                    coverage_from=NOW - timedelta(days=30),
                    incoming_complete=True,
                )

    def test_extended_source_snapshot_is_rejected_before_feature_computation(self):
        from dataclasses import fields

        public = self.source()
        values = {field.name: getattr(public, field.name) for field in fields(public)}
        for role in ("lawful-role", "fraud-role"):
            with self.subTest(role=role), self.assertRaisesRegex(ValueError, "typed_source_snapshot_required"):
                self.project([], source=PrivateSource(**values, role=role))

    def test_native_identifier_boundary_rejects_private_string_joins_at_every_entry(self):
        for name, value in (
            ("event_id", "a"),
            ("instruction_id", "instruction-a"),
            ("sender_account_id", "alice"),
            ("receiver_account_id", "receiver"),
            ("source_id", "ledger"),
            ("observing_bank_id", "bank"),
        ):
            with self.subTest(record_field=name), self.assertRaisesRegex(ValueError, "nonempty_identifier_required"):
                self.transfer("a", **{name: PrivateIdentifier(value)})
        for name, value in (
            ("source_id", "ledger"),
            ("observing_bank_id", "bank"),
            ("receiver_account_id", "receiver"),
            ("receiver_bank_id", "bank"),
        ):
            with self.subTest(source_field=name), self.assertRaisesRegex(ValueError, "nonempty_identifier_required"):
                self.source(**{name: PrivateIdentifier(value)})
        for name, value in (("receiver_account_id", "receiver"), ("candidate_instruction_id", "candidate")):
            with self.subTest(candidate_field=name), self.assertRaisesRegex(ValueError, "nonempty_identifier_required"):
                self.project([], **{name: PrivateIdentifier(value)})

    def test_visibility_requires_native_enum_string_before_reflected_equality(self):
        for value in (ReflectedVisibility(), PrivateIdentifier("none")):
            with (
                self.subTest(value_type=type(value).__name__),
                self.assertRaisesRegex(ValueError, "unknown_onward_visibility"),
            ):
                self.source(onward_visibility=value)
        self.assertIsNone(self.project([], source=self.source(onward_visibility="none"))["outgoing_observed_count_1h"])
        self.assertEqual(
            self.project([], source=self.source(onward_visibility="established_feed"))["outgoing_observed_count_1h"], 0
        )

    def test_native_datetime_boundary_rejects_hidden_normalization_and_comparison_state(self):
        private = PrivateDateTime(2026, 10, 3, 11, 50, tzinfo=timezone.utc)
        private.private_included = True
        for name in ("occurred_at", "observed_at"):
            with (
                self.subTest(record_field=name),
                self.assertRaisesRegex(ValueError, "timezone_aware_datetime_required"),
            ):
                self.transfer("a", **{name: private})
        with self.assertRaisesRegex(ValueError, "timezone_aware_datetime_required"):
            ObservationCutoff(private, 100)
        with self.assertRaisesRegex(ValueError, "timezone_aware_datetime_required"):
            self.source(coverage_from=private)

    def test_native_zoneinfo_times_normalize_to_exact_utc_with_literal_history(self):
        zone = ZoneInfo("Europe/Moscow")
        cutoff = ObservationCutoff(datetime(2026, 10, 3, 15, tzinfo=zone), 100)
        row = self.transfer(
            "a",
            amount_minor=150,
            occurred_at=datetime(2026, 10, 3, 14, 50, tzinfo=zone),
            observed_at=datetime(2026, 10, 3, 14, 50, tzinfo=zone),
        )
        source = self.source(as_of=cutoff, incoming_complete=True, coverage_from=datetime(2026, 9, 3, 15, tzinfo=zone))
        for value in (cutoff.at, row.occurred_at, row.observed_at, source.coverage_from):
            self.assertIs(type(value), datetime)
            self.assertIs(value.tzinfo, timezone.utc)
        self.assertEqual(row.occurred_at.isoformat(), "2026-10-03T11:50:00+00:00")
        result = self.project([row], cutoff=cutoff, source=source)
        self.assertEqual(result["incoming_total_minor_1h"], 150)
        self.assertEqual(result["incoming_complete_30d"], 1)

    def test_native_datetime_normalization_does_not_retain_mutable_timezone_state(self):
        zone = MutableOffsetTimezone()
        value = datetime(2026, 10, 3, 11, 50, tzinfo=zone)
        row = self.transfer("a", occurred_at=value, observed_at=value, amount_minor=150)
        self.assertIs(type(row.occurred_at), datetime)
        self.assertIs(row.occurred_at.tzinfo, timezone.utc)
        before = self.project([row])
        self.assertEqual(before["incoming_observed_minor_1h"], 150)
        zone.offset = timedelta(hours=2)
        self.assertEqual(self.project([row]), before)
        self.assertEqual(row.occurred_at.isoformat(), "2026-10-03T11:50:00+00:00")


if __name__ == "__main__":
    unittest.main()
