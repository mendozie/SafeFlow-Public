"""Exercise each reaction on an isolated, post-assessment copy of the pinned archive."""

import json
import os
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from unittest import skipUnless

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from bank.models import Account, Journal, Ledger, Payment, World

ARCHIVE = Path(os.environ.get("SAFEFLOW_WARNING_ARCHIVE", settings.BASE_DIR / ".local/b179-native-20261022/support-v1"))
PACKET_SHA256 = "c15846a5c9a0d344e7f28015d95d1af5f233252fe6544fad7b8535d8f306b55a"
FIXTURE_SHA256 = "d568e633b6a8881cbae437f0af4f79fb50c9b1dbd30f29e768872b21f1f45a63"


def pinned(name, expected):
    raw = (ARCHIVE / name).read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise AssertionError(f"Archive checksum mismatch: {name}")
    return json.loads(raw)


@skipUnless(
    (ARCHIVE / "demo-fixture.json").is_file() and (ARCHIVE / "packet.json").is_file(), "requires local pinned archive"
)
class ArchivedWarningMoneyTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        packet = pinned("packet.json", PACKET_SHA256)
        cls.rows = {row["task_id"]: row for row in packet["rows"] if row["task_id"] in ("L3:1", "A1:1")}
        fixture = pinned("demo-fixture.json", FIXTURE_SHA256)
        cls.archived = {row["pk"]: row["fields"] for row in fixture if row["model"] == "bank.payment"}
        cls.accounts = {row["pk"]: row["fields"] for row in fixture if row["model"] == "bank.account"}
        cls.ledger = [row["fields"] for row in fixture if row["model"] == "bank.ledger"]
        cls.receipts = [row["fields"] for row in fixture if row["model"] == "bank.journal"]
        features = cls.rows["L3:1"]["assessment"]["features"]
        assert len(features) == 179 and features == cls.rows["A1:1"]["assessment"]["features"]

    def check_reaction(self, task, gold, action):
        row = self.rows[task]
        saved = self.archived[row["payment_id"]]
        self.assertEqual(row["gold"], gold)
        self.assertEqual((row["final_state"], saved["state"]), ("settled", "settled"))
        original_receipts = [r["kind"] for r in self.receipts if r["payment"] == row["payment_id"]]
        self.assertEqual(original_receipts, ["awaiting_confirmation", "confirmed", "settled"])
        self.assertEqual(saved["assessment"], row["assessment"])
        self.assertEqual(saved["policy"]["action"], "confirm")
        self.assertGreaterEqual(saved["assessment"]["model_score"], saved["assessment"]["policy_config"]["threshold"])
        amount = saved["amount"]
        self.assertEqual(amount, 4_500_000)
        snapshot = saved["assessment"]["input_snapshot"]["candidate"]
        owner = get_user_model().objects.create_user("sender", pk=saved["actor"])
        other = get_user_model().objects.create_user("recipient")
        at = datetime.fromisoformat(saved["created_at"])
        world = World.objects.create(
            pk=saved["world"], name="post-assessment copy", clock=at, sequence=saved["event"]["event_seq"]
        )
        source = Account.objects.create(
            pk=saved["source"], owner=owner, world=world, balance=snapshot["available_minor"], reserved=amount
        )
        # Undo this and later postings on the archived recipient to obtain its pre-decision balance.
        later = sum(
            r["delta"]
            for r in self.ledger
            if r["account"] == saved["target"] and self.archived[r["payment"]]["event"]["event_seq"] >= world.sequence
        )
        initial_target = self.accounts[saved["target"]]["balance"] - later
        self.assertEqual((source.balance, initial_target), (5_500_000, 0))
        target = Account.objects.create(pk=saved["target"], owner=other, world=world, balance=initial_target)
        payment = Payment.objects.create(
            pk=row["payment_id"],
            world=world,
            actor=owner,
            source=source,
            target=target,
            state="awaiting_confirmation",
            created_at=at,
            deadline=datetime.fromisoformat(saved["deadline"]),
            **{key: saved[key] for key in ("amount", "body", "event", "idempotency_key", "policy", "assessment")},
        )
        Journal.objects.create(payment=payment, kind=payment.state, at=at)
        client = APIClient()
        client.force_authenticate(owner)
        url = f"/api/transfers/{payment.pk}/"
        self.assertEqual(client.get(url).data["allowed_actions"], ["confirm", "cancel"])
        self.assertEqual(client.get("/api/accounts/").data[0]["available_minor"], "1000000")
        for event in ("shown", "shown", action + "_clicked", action + "_clicked"):
            result = client.post(url + "warning/", {"version": "transfer-warning.v1", "event": event}, format="json")
            self.assertEqual(result.status_code, 200, result.content)
        final = "settled" if action == "confirm" else "cancelled"
        for _ in range(2):
            result = client.post(url + action + "/")
            self.assertEqual(result.status_code, 200, result.content)
            self.assertEqual(result.data["state"], final)
        detail = client.get(url).data
        self.assertEqual(
            (detail["allowed_actions"], detail["state"], detail["assessment"]), ([], final, saved["assessment"])
        )
        kinds = [r["kind"] for r in detail["journal"]]
        self.assertEqual(
            (kinds.count("warning_shown"), kinds.count("warning_" + action + "_clicked"), kinds.count(final)), (1, 1, 1)
        )
        source.refresh_from_db()
        target.refresh_from_db()
        expected = (1_000_000, 4_500_000) if action == "confirm" else (5_500_000, 0)
        self.assertEqual((source.balance, target.balance), expected)
        self.assertEqual(source.reserved, 0)
        self.assertEqual(client.get("/api/accounts/").data[0]["available_minor"], str(expected[0]))
        postings = list(Ledger.objects.filter(payment=payment).order_by("delta").values_list("account_id", "delta"))
        self.assertEqual(postings, [(source.pk, -amount), (target.pk, amount)] if action == "confirm" else [])

    def test_lawful_cancels(self):
        self.check_reaction("L3:1", "lawful", "cancel")

    def test_lawful_confirms(self):
        self.check_reaction("L3:1", "lawful", "confirm")

    def test_deceived_cancels(self):
        self.check_reaction("A1:1", "APP", "cancel")

    def test_deceived_confirms(self):
        self.check_reaction("A1:1", "APP", "confirm")
