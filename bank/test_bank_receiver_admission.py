"""Literal receiver-source tests; the rules-only DB probe is separately opt-in."""

import copy
import json
import os
import unittest
from datetime import datetime, timedelta, timezone

from scripts.phase4.bank_probe_runner import ProbeCaseGuardMixin
from scripts.phase4.bank_receiver_snapshot import bank_receiver_snapshot

NOW = datetime(2026, 10, 8, 12, tzinfo=timezone.utc)


def cash_row(pk, kind="cash_inflow", *, instruction="incoming", **updates):
    row = {
        "pk": pk,
        "world_id": "world",
        "account_id": "receiver",
        "at": NOW - timedelta(minutes=10),
        "kind": kind,
        "amount_minor": 100,
        "instruction_id": instruction,
        "payload": {"inflow_type": "other"} if kind == "cash_inflow" else {},
    }
    row.update(updates)
    return row


def payment_ref(*, source="sender", target="receiver", **updates):
    ref = {
        "world_id": "world",
        "source_account_id": source,
        "target_account_id": target,
        "amount_minor": 100,
        "created_at": NOW - timedelta(minutes=20),
    }
    ref.update(updates)
    return ref


class ReceiverSnapshotLiteralTests(unittest.TestCase):
    def snapshot(self, rows, refs=None, **updates):
        arguments = {
            "world_id": "world",
            "receiver_account_id": "receiver",
            "candidate_instruction_id": "candidate",
            "cutoff_at": NOW,
            "cutoff_pk": 100,
        }
        arguments.update(updates)
        return bank_receiver_snapshot(rows, refs or {}, **arguments)

    def test_linked_cash_edges_are_account_scoped_and_counterparties_are_join_keys(self):
        result = self.snapshot(
            [cash_row(1), cash_row(2, "cash_outflow", instruction="outgoing")],
            {
                "incoming": payment_ref(),
                "outgoing": payment_ref(source="receiver", target="destination"),
            },
        )
        for direction in ("incoming", "outgoing"):
            self.assertEqual(result[direction]["observed_count"], 1)
            self.assertEqual(result[direction]["observed_minor"], 100)
            self.assertEqual(result[direction]["linked_transfer_count"], 1)
            self.assertEqual(result[direction]["distinct_counterparties_lower_bound"], 1)
            self.assertEqual(result[direction]["distinct_counterparties_observed"], 1)
            self.assertEqual(result[direction]["unresolved_count"], 0)
        self.assertEqual(result["coverage"], "observed_rows_only")
        self.assertNotIn("sender", repr(result))
        self.assertNotIn("destination", repr(result))

    def test_all_rows_require_strict_ingestion_pk_even_when_backdated(self):
        rows = [cash_row(100, at=NOW), cash_row(101, at=NOW - timedelta(hours=1))]
        self.assertEqual(self.snapshot(rows)["incoming"]["observed_count"], 0)

    def test_event_time_scope_candidate_and_nonsettlement_guards(self):
        rows = [
            cash_row(1, at=NOW + timedelta(seconds=1)),
            cash_row(2, at=NOW - timedelta(days=1, seconds=1)),
            cash_row(3, world_id="other-world"),
            cash_row(4, account_id="same-owner-other-account"),
            cash_row(5, instruction="candidate"),
            cash_row(6, "release"),
            cash_row(7, "decline"),
            cash_row(8, "attempt"),
        ]
        self.assertEqual(self.snapshot(rows)["incoming"]["observed_count"], 0)

    def test_same_clock_observed_prior_and_lookback_boundary_are_included(self):
        rows = [cash_row(1, at=NOW), cash_row(2, at=NOW - timedelta(days=1), instruction="two")]
        result = self.snapshot(rows)
        self.assertEqual(result["incoming"]["observed_count"], 2)
        self.assertEqual(result["incoming"]["unresolved_count"], 2)

    def test_missing_link_is_unknown_not_safe_zero(self):
        result = self.snapshot([cash_row(1, instruction=None, payload={"inflow_type": "salary"})])
        self.assertEqual(result["incoming"]["observed_minor"], 100)
        self.assertEqual(result["incoming"]["unresolved_count"], 1)
        self.assertIsNone(result["incoming"]["distinct_counterparties_observed"])
        self.assertEqual(result["incoming"]["distinct_counterparties_lower_bound"], 0)

    def test_unsupported_inflow_is_unresolved_even_with_coincidental_payment_reference(self):
        result = self.snapshot([cash_row(1, payload={"inflow_type": "bank_credit"})], {"incoming": payment_ref()})
        self.assertEqual(result["incoming"]["linked_transfer_count"], 0)
        self.assertEqual(result["incoming"]["unresolved_count"], 1)
        self.assertIsNone(result["incoming"]["distinct_counterparties_observed"])

    def test_static_payment_reference_must_match_world_endpoint_amount_and_time(self):
        for updates in (
            {"world_id": "other"},
            {"target_account_id": "other"},
            {"amount_minor": 101},
            {"created_at": NOW},
        ):
            with self.subTest(updates=updates), self.assertRaisesRegex(ValueError, "reference_mismatch"):
                self.snapshot([cash_row(1)], {"incoming": payment_ref(**updates)})

    def test_mutable_and_private_metadata_are_rejected(self):
        for key in ("state", "confirmed", "fraud", "case", "assessment"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "nonpublic_payment_reference"):
                self.snapshot([cash_row(1)], {"incoming": payment_ref(**{key: "hidden"})})
        with self.assertRaisesRegex(ValueError, "nonpublic_financial_row"):
            self.snapshot([cash_row(1, owner_truth="APP")])
        with self.assertRaisesRegex(ValueError, "nonpublic_financial_payload"):
            self.snapshot([cash_row(1, payload={"private_label": True})])
        with self.assertRaisesRegex(ValueError, "nonpublic_financial_payload"):
            self.snapshot([cash_row(1, payload={"recipient_id": {"truth": True}})])

    def test_duplicate_rows_are_idempotent_but_conflicting_rows_or_edges_fail(self):
        row = cash_row(1)
        self.assertEqual(self.snapshot([row, copy.deepcopy(row)])["incoming"]["observed_count"], 1)
        with self.assertRaisesRegex(ValueError, "conflicting_financial_row"):
            self.snapshot([row, cash_row(1, amount_minor=101)])
        with self.assertRaisesRegex(ValueError, "duplicate_settlement_edge"):
            self.snapshot([row, cash_row(2)], {"incoming": payment_ref()})

    def test_opaque_id_renaming_does_not_change_aggregates_or_mutate_inputs(self):
        rows, refs = [cash_row(1)], {"incoming": payment_ref()}
        saved = copy.deepcopy((rows, refs))
        expected = self.snapshot(rows, refs)
        self.assertEqual((rows, refs), saved)
        renamed = self.snapshot([cash_row(1, instruction="renamed")], {"renamed": payment_ref(source="renamed-source")})
        self.assertEqual(renamed, expected)

    def test_invalid_cutoff_and_money_fail_closed(self):
        for updates in ({"cutoff_pk": True}, {"cutoff_at": NOW.replace(tzinfo=None)}, {"lookback": timedelta(0)}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                self.snapshot([], **updates)
        with self.assertRaisesRegex(ValueError, "nonnegative_minor_required"):
            self.snapshot([cash_row(1, amount_minor=True)])


RECEIVER_OPT_IN = os.environ.get("SAFEFLOW_RECEIVER_ADMISSION") == "1"
DatabaseTestCase = unittest.TestCase
if RECEIVER_OPT_IN:
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.core.exceptions import ImproperlyConfigured
    from django.db import connection
    from django.test import TestCase
    from rest_framework.test import APIClient

    from bank.financial_events import history, record
    from bank.financial_models import FinancialEvent
    from bank.models import Account, Ledger, Payment, World
    from safeflow.features import FEATURE_NAMES as LEGACY_FEATURE_NAMES
    from scripts.phase4.bank_probe_runner import require_probe_context
    from scripts.phase4.event_policy_projector import FEATURE_NAMES, project

    # Discovery guard runs before Django can create/open a test database.
    try:
        require_probe_context("receiver", settings.DATABASES["default"])
    except ValueError as exc:
        raise ImproperlyConfigured(str(exc)) from exc
    database = os.environ.get("SAFEFLOW_DATABASE", "")
    test_database = os.environ.get("SAFEFLOW_TEST_DATABASE", "")
    configured = settings.DATABASES["default"]
    if not (
        database.startswith("safeflow_receiver_admission")
        and test_database == "test_" + database
        and configured["ENGINE"] == "django.db.backends.postgresql"
        and configured["HOST"] in ("127.0.0.1", "localhost")
        and configured["NAME"] == database
        and configured.get("TEST", {}).get("NAME") == test_database
    ):
        raise ImproperlyConfigured("explicit_dedicated_receiver_admission_test_database_required")
    DatabaseTestCase = TestCase


@unittest.skipUnless(RECEIVER_OPT_IN, "rules-only API probe requires separate registration and dedicated test DB")
class BankReceiverAdmissionTests(ProbeCaseGuardMixin, DatabaseTestCase):
    probe_enabled = RECEIVER_OPT_IN
    databases = {"default"} if RECEIVER_OPT_IN else set()

    def require_probe_case_context(self):
        try:
            require_probe_context("receiver", settings.DATABASES["default"])
        except ValueError as exc:
            raise ImproperlyConfigured(str(exc)) from exc

    @classmethod
    def setUpClass(cls):
        if connection.settings_dict["NAME"] != os.environ["SAFEFLOW_TEST_DATABASE"]:
            raise ImproperlyConfigured("receiver_admission_requires_test_database")
        super().setUpClass()

    def fixture(self, name, *, financial):
        world = World.objects.create(
            name=name,
            clock=NOW - timedelta(hours=3),
            **(
                {"financial_policy": {"enable_cash": True, "mode": "rules", "strength": 1, "reaction": "verify"}}
                if financial
                else {}
            ),
        )
        accounts, clients = {}, {}
        for role in ("A", "B", "R", "C", "S"):
            owner = get_user_model().objects.create_user(name + role)
            accounts[role] = Account.objects.create(world=world, owner=owner, name=role, balance=1_000_000)
            clients[role] = APIClient()
            clients[role].force_authenticate(owner)
        return world, accounts, clients

    def transfer(self, fixture, source, target, amount, key):
        _, accounts, clients = fixture
        body = {
            "source": str(accounts[source].pk),
            "target": str(accounts[target].pk),
            "amount_minor": str(amount),
            "idempotency_key": key,
            "note": "",
        }
        response = clients[source].post("/api/transfers/", body, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        payment = Payment.objects.get(pk=response.data["id"])
        return payment, body

    def snapshot(self, fixture, candidate):
        world, accounts, _ = fixture
        rows = [
            {
                "pk": row.pk,
                "world_id": str(row.world_id),
                "account_id": row.account_id,
                "at": row.at,
                "kind": row.kind,
                "amount_minor": row.amount_minor,
                "instruction_id": row.instruction_id,
                "payload": row.payload,
            }
            for row in FinancialEvent.objects.all()
        ]
        # Explicit immutable join metadata only. No Payment state/confirmed/assessment.
        refs = {
            str(pk): {
                "world_id": str(world_id),
                "source_account_id": str(source),
                "target_account_id": str(target),
                "amount_minor": amount,
                "created_at": created_at,
            }
            for pk, world_id, source, target, amount, created_at in Payment.objects.values_list(
                "pk", "world_id", "source_id", "target_id", "amount", "created_at"
            )
        }
        observed = candidate.assessment["financial_event"]
        return bank_receiver_snapshot(
            rows,
            refs,
            world_id=str(world.pk),
            receiver_account_id=str(accounts["R"].pk),
            candidate_instruction_id=str(candidate.pk),
            cutoff_at=NOW,
            cutoff_pk=observed["sequence"],
        )

    def test_prior_other_client_transfers_change_receiver_context_at_identical_sender_a27(self):
        control = self.fixture("receiver-control", financial=True)
        linked = self.fixture("receiver-linked", financial=True)
        world, accounts, clients = linked
        for source, target, amount, key in (
            ("A", "R", 100_000, "a-r"),
            ("B", "R", 150_000, "b-r"),
            ("R", "C", 80_000, "r-c"),
        ):
            payment, _ = self.transfer(linked, source, target, amount, key)
            self.assertEqual(payment.state, "settled")
            self.assertIsNone(payment.assessment["model_score"])
            world.clock += timedelta(minutes=30)
            world.save(update_fields=["clock"])
        candidates = []
        for fixture in (control, linked):
            fixture[0].clock = NOW
            fixture[0].save(update_fields=["clock"])
            candidate, body = self.transfer(fixture, "S", "R", 10_000, fixture[0].name + "candidate")
            self.assertEqual(candidate.state, "settled")
            self.assertEqual(candidate.assessment["detector"], "financial-rules.v1")
            self.assertEqual(candidate.assessment["model_status"], "not_evaluated")
            self.assertIsNone(candidate.assessment["model_score"])
            observed = candidate.assessment["financial_event"]
            prefix = history(fixture[0], fixture[1]["S"].owner_id, NOW, before_sequence=observed["sequence"])
            self.assertEqual(prefix, [])
            self.assertEqual(project(prefix, observed), candidate.assessment["features"])
            self.assertEqual(len(candidate.assessment["features"]), 27)
            self.assertEqual(set(candidate.assessment["features"]), set(FEATURE_NAMES))
            self.assertIsNone(candidate.assessment["features"]["device_changed"])
            candidates.append(candidate)
        self.assertEqual(candidates[0].assessment["features"], candidates[1].assessment["features"])
        baseline, changed = self.snapshot(control, candidates[0]), self.snapshot(linked, candidates[1])
        self.assertEqual(baseline["incoming"]["observed_count"], 0)
        self.assertEqual(baseline["outgoing"]["observed_count"], 0)
        self.assertEqual(changed["incoming"]["linked_transfer_count"], 2)
        self.assertEqual(changed["incoming"]["linked_transfer_minor"], 250_000)
        self.assertEqual(changed["incoming"]["distinct_counterparties_observed"], 2)
        self.assertEqual(changed["outgoing"]["linked_transfer_count"], 1)
        self.assertEqual(changed["outgoing"]["linked_transfer_minor"], 80_000)
        self.assertEqual(changed["outgoing"]["distinct_counterparties_observed"], 1)
        candidate = candidates[1]
        duplicate = clients["S"].post("/api/transfers/", body, format="json")
        self.assertEqual(duplicate.status_code, 200, duplicate.data)
        self.assertEqual(duplicate.data["id"], str(candidate.pk))
        self.assertEqual(self.snapshot(linked, candidate), changed)
        self.assertEqual(
            sorted(Ledger.objects.filter(payment=candidate).values_list("delta", flat=True)), [-10_000, 10_000]
        )
        accounts["S"].refresh_from_db()
        accounts["R"].refresh_from_db()
        self.assertEqual((accounts["S"].balance, accounts["S"].reserved), (990_000, 0))
        self.assertEqual((accounts["R"].balance, accounts["R"].reserved), (1_180_000, 0))

        # Characterize the existing backdated-insert leak; do not repair product history().
        late = record(
            world=world,
            owner_id=accounts["R"].owner_id,
            account_id=str(accounts["R"].pk),
            event_key="late-backdated-control",
            at=NOW - timedelta(hours=1),
            kind="cash_inflow",
            amount_minor=777,
            payload={"inflow_type": "unknown"},
        )
        cutoff = candidate.assessment["financial_event"]["sequence"]
        self.assertGreater(late.pk, cutoff)
        current_history = history(world, accounts["R"].owner_id, NOW, before_sequence=cutoff)
        self.assertIn(late.pk, [row["sequence"] for row in current_history])
        self.assertEqual(self.snapshot(linked, candidate), changed)
        declined, _ = self.transfer(linked, "S", "R", 2_000_000, "declined-control")
        self.assertEqual(declined.state, "declined")
        self.assertFalse(FinancialEvent.objects.filter(instruction_id=str(declined.pk), kind="cash_inflow").exists())
        print(
            "BANK_RECEIVER_ADMISSION "
            + json.dumps(
                {
                    "receiver_snapshot": changed,
                    "sender_a27_identical": True,
                    "legacy_history_includes_late_backdated": True,
                    "snapshot_excludes_late_backdated": True,
                    "fit_calls": 0,
                    "predict_calls": 0,
                    "scope": "source_admission_only_no_fraud_claim",
                },
                sort_keys=True,
            )
        )

    def test_default_world_retains_legacy_12_features_and_inactive_model(self):
        fixture = self.fixture("receiver-default", financial=False)
        world, accounts, clients = fixture
        self.assertEqual(world.financial_policy, {})
        self.assertEqual(world.detector_mode, "rules")
        self.assertIsNone(world.artifact_id)
        candidate, _ = self.transfer(fixture, "S", "R", 10_000, "default-manual")
        self.assertEqual(candidate.state, "settled")
        self.assertEqual(candidate.assessment["features_version"], "features.v2")
        self.assertEqual(set(candidate.assessment["features"]), set(LEGACY_FEATURE_NAMES))
        self.assertEqual(len(candidate.assessment["features"]), 12)
        self.assertEqual(candidate.assessment["model_status"], "not_active")
        self.assertIsNone(candidate.assessment["model_score"])
        cancelled, _ = self.transfer(fixture, "S", "C", 600_000, "cancelled-control")
        self.assertEqual(cancelled.state, "awaiting_confirmation")
        response = clients["S"].post(f"/api/transfers/{cancelled.pk}/cancel/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["state"], "cancelled")
        self.assertFalse(FinancialEvent.objects.filter(instruction_id=str(cancelled.pk), kind="cash_inflow").exists())
        accounts["S"].refresh_from_db()
        self.assertEqual((accounts["S"].balance, accounts["S"].reserved), (990_000, 0))
        print(
            "BANK_DEFAULT_CONTRACT "
            + json.dumps(
                {
                    "features_version": "features.v2",
                    "feature_count": 12,
                    "model_status": "not_active",
                    "fit_calls": 0,
                    "predict_calls": 0,
                    "scope": "isolated_default_world_only",
                },
                sort_keys=True,
            )
        )


if __name__ == "__main__":
    unittest.main()
