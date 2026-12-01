"""Independent public-plan parity: generator executor versus persisted bank services.

No expected feature is recomputed from bank history. All expected vectors and
closing positions come from execute_plan on the same public instructions.
"""

from copy import deepcopy
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from bank import credit_engine
from bank.credit_api import create_offer
from bank.credit_models import CreditFacility, CreditInstruction
from bank.credit_service import dispatch
from bank.financial_events import record
from bank.models import Account, World
from bank.services import advance_world, create_transfer
from safeflow.contracts import Money, ObservedEvent
from scripts.phase4.event_policy_projector import FEATURE_NAMES, source_hash
from scripts.phase4.event_policy_world import START, execute_plan


def public_plan():
    """Public inputs only; same settled payee is revisited before and after draw."""
    specs = [
        (5 * 3600, "cash", "transfer", "payee-one", 100_000),
        (5 * 3600 + 600, "cash", "transfer", "payee-one", 120_000),
        (5 * 3600 + 1200, "cash", "transfer", "payee-two", 80_000),
        (5 * 3600 + 1800, "credit", "transfer", "customer-cash", 1_000_000),
        (5 * 3600 + 2400, "cash", "transfer", "payee-two", 600_000),
        (5 * 3600 + 3000, "credit", "purchase", "merchant:demo-shop", 200_000),
        (6 * 3600, "credit", "purchase", "merchant:demo-shop", 100_000),
        (30 * 3600, "cash", "transfer", "payee-one", 350_000),
    ]
    instructions = [
        {
            "instruction_id": f"public-{index}",
            "at": (START + timedelta(seconds=seconds)).isoformat(),
            "account_id": account,
            "operation_kind": kind,
            "recipient_id": recipient,
            "amount_minor": amount,
            "device_changed": None,
            "response": "confirm",
            "response_delay": 0,
        }
        for index, (seconds, account, kind, recipient, amount) in enumerate(specs)
    ]
    instructions[3]["funding"] = {"inflow_type": "bank_credit", "amount_minor": 1_000_000}
    return {
        "owner_id": "customer",
        "initial_cash_minor": 5_000_000,
        "initial_known_recipients": [],
        "instructions": instructions,
    }


class FinancialPlanParityTests(TestCase):
    def bank_replay(self, plan):
        owner = get_user_model().objects.create_user("parity-owner")
        owner.groups.add(Group.objects.get_or_create(name="researcher")[0])
        world = World.objects.create(
            name="Independent public replay",
            clock=START,
            financial_policy={
                "mode": "rules",
                "strength": 1_000_000,
                "reaction": "verify",
                "enable_cash": True,
                "projector_hash": source_hash(),
            },
        )
        cash = Account.objects.create(world=world, owner=owner, name="Cash", balance=plan["initial_cash_minor"])
        recipients = {plan["owner_id"] + "-cash": cash}
        labels = {i["recipient_id"] for i in plan["instructions"] if i["operation_kind"] == "transfer"} - set(
            recipients
        )
        for label in sorted(labels):
            other = get_user_model().objects.create_user("parity-" + label)
            recipients[label] = Account.objects.create(world=world, owner=other, name=label, balance=0)
        record(
            world=world,
            owner_id=owner.pk,
            account_id=str(cash.pk),
            event_key="opening",
            at=START,
            kind="opening",
            amount_minor=plan["initial_cash_minor"],
        )
        card, _ = create_offer(owner, {"account": str(cash.pk), "limit_minor": "10000000", "idempotency_key": "offer"})
        dispatch(owner, card.pk, {"command": "accept", "idempotency_key": "accept"})
        observed = []
        outcomes = []
        for instruction in plan["instructions"]:
            world.refresh_from_db()
            at = datetime.fromisoformat(instruction["at"])
            advance_world(owner, world.pk, int((at - world.clock).total_seconds()))
            world.refresh_from_db()
            iid = instruction["instruction_id"]
            if instruction["account_id"] == "cash":
                target = recipients[instruction["recipient_id"]]
                event = ObservedEvent(
                    stream_id=world.pk,
                    event_id=uuid5(NAMESPACE_URL, str(world.pk) + iid),
                    event_seq=world.sequence + 1,
                    occurred_at=at,
                    source_account_id=cash.pk,
                    target_account_id=target.pk,
                    money=Money(amount_minor=str(instruction["amount_minor"])),
                    transfer_kind="peer",
                    recipient_new=None,
                    device_changed=instruction["device_changed"],
                )
                payment, _ = create_transfer(
                    owner,
                    {
                        "source": str(cash.pk),
                        "target": str(target.pk),
                        "amount_minor": str(instruction["amount_minor"]),
                        "idempotency_key": iid,
                    },
                    public_event=event.model_dump(mode="json"),
                )
                outcomes.append(payment.state)
                observed.append(payment.assessment["features"])
            else:
                body = {
                    "command": "spend",
                    "idempotency_key": iid,
                    "operation_kind": instruction["operation_kind"],
                    "amount_minor": str(instruction["amount_minor"]),
                }
                if instruction["operation_kind"] == "purchase":
                    body["merchant"] = "demo-shop"
                else:
                    body["target"] = str(recipients[instruction["recipient_id"]].pk)
                dispatch(owner, card.pk, body)
                operation = CreditInstruction.objects.get(facility=card, body__idempotency_key=iid)
                outcomes.append(operation.state)
                observed.append(operation.assessment["features"])
        cash.refresh_from_db()
        card = CreditFacility.objects.get(pk=card.pk)
        return observed, cash.balance, credit_engine.view(card.state), outcomes

    def assert_plan_parity(self, plan, *, expected_cash=4_750_000):
        expected = execute_plan(plan, retain_trace=True)
        actual, cash, credit, outcomes = self.bank_replay(plan)
        self.assertEqual(len(actual), len(expected["rows"]))
        for index, (bank_features, lab_row) in enumerate(zip(actual, expected["rows"], strict=True)):
            self.assertEqual(
                outcomes[index], "settled" if lab_row["eligible"] else "declined", lab_row["instruction_id"]
            )
            self.assertEqual(set(bank_features), set(FEATURE_NAMES))
            for field in FEATURE_NAMES:
                with self.subTest(instruction=index, feature=field):
                    self.assertEqual(bank_features[field], lab_row["features"][field])
        self.assertEqual(cash, expected["cash_final_minor"])
        for field in ("principal_minor", "fees_minor", "interest_minor", "available_minor", "full_payoff_minor"):
            with self.subTest(closing=field):
                self.assertEqual(credit[field], expected["credit"][field])
        self.assertEqual(cash, expected_cash)
        self.assertEqual(credit["principal_minor"], 1_300_000)
        self.assertEqual(credit["fees_minor"], 60_000)
        self.assertEqual(credit["available_minor"], 8_640_000)
        self.assertEqual(credit["full_payoff_minor"], 1_361_315)
        self.assertEqual(actual[0]["recipient_new"], 1)
        self.assertEqual(actual[1]["recipient_new"], 0)
        self.assertEqual(actual[3]["recipient_new"], 0)
        self.assertEqual(actual[3]["bank_credit_inflow_24h"], 0)
        self.assertEqual(actual[4]["bank_credit_inflow_24h"], 1_000_000)
        self.assertEqual(actual[6]["recipient_new"], 0)
        return actual, outcomes

    def test_all_predecision_features_and_closing_money_match_public_plan(self):
        self.assert_plan_parity(public_plan())

    def test_observable_cash_device_change_matches_without_inventing_credit_device(self):
        plan = public_plan()
        plan["instructions"][2]["device_changed"] = True
        self.assert_plan_parity(plan)

    def test_insufficient_cash_and_credit_do_not_register_a_payee_as_settled(self):
        plan = public_plan()
        for offset, account, amount in ((60, "cash", 6_000_000), (120, "credit", 9_000_000), (180, "cash", 50_000)):
            plan["instructions"].append(
                {
                    "instruction_id": f"insufficient-{offset}",
                    "at": (START + timedelta(hours=30, seconds=offset)).isoformat(),
                    "account_id": account,
                    "operation_kind": "transfer",
                    "recipient_id": "payee-three",
                    "amount_minor": amount,
                    "device_changed": None,
                    "response": "confirm",
                    "response_delay": 0,
                }
            )
        actual, outcomes = self.assert_plan_parity(plan, expected_cash=4_700_000)
        self.assertEqual(outcomes[-3:], ["declined", "declined", "settled"])
        self.assertEqual(actual[-1]["recipient_new"], 1)
        self.assertEqual(actual[-1]["decline_count_24h"], 2)
        self.assertEqual(actual[-1]["outstanding_reserved_minor"], 0)

    def test_renaming_public_identifiers_cannot_change_generator_features(self):
        original = public_plan()
        renamed = deepcopy(original)
        renamed["owner_id"] = "different-owner"
        for index, instruction in enumerate(renamed["instructions"]):
            instruction["instruction_id"] = f"different-id-{index}"
            instruction["recipient_id"] = "renamed-" + instruction["recipient_id"]
        before, after = execute_plan(original), execute_plan(renamed)
        self.assertEqual([row["features"] for row in before["rows"]], [row["features"] for row in after["rows"]])
        self.assertEqual(before["cash_final_minor"], after["cash_final_minor"])
