"""Tiny RR01 witness through real bank API/PostgreSQL; contains no study inputs."""

import argparse
import hashlib
import json
import os
import sys
import traceback
import uuid
from datetime import datetime, timedelta
from datetime import timezone as datetime_timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / ".local" / "phase4" / "risk-checks-20261013-r1"
SOURCES = (
    "bank/rr_policy.py",
    "bank/rr_settings.py",
    "bank/services.py",
    "bank/authorization.py",
    "bank/models.py",
    "bank/test_transaction_authorization.py",
    "scripts/phase4/rr_core.py",
    "scripts/phase4/rr_bank_witness.py",
    "scripts/phase4/receiver_information.py",
    "scripts/phase4/receiver_information_bank.py",
    "scripts/phase4/receiver_observation_v1.py",
)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def qualify(log):
    from cryptography.hazmat.primitives.asymmetric import ec
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Group
    from django.db import DatabaseError, connection, transaction
    from django.test import override_settings
    from django.utils import timezone
    from django.utils.dateparse import parse_datetime
    from fido2.cose import ES256
    from fido2.utils import websafe_encode
    from fido2.webauthn import AttestedCredentialData
    from rest_framework.test import APIClient

    from bank import test_transaction_authorization as ta01
    from bank.authorization_models import AuthorizationCredential, PaymentAuthorization
    from bank.models import Account, AuditEntry, Case, Journal, Ledger, Payment, World
    from bank.services import process_due

    database = settings.DATABASES["default"]
    if (
        not database["NAME"].startswith("rr01_")
        or database["PORT"] != "55516"
        or database["HOST"] != "127.0.0.1"
        or settings.SAFEFLOW_RR01_ENABLED is not True
        or settings.AUTHORIZATION_ORIGIN != "http://localhost:8816"
    ):
        raise ValueError("RR01 witness requires its exact isolated settings")
    run_tag = uuid.uuid4().hex[:12]
    source_ref = {"source_kind": "actual_postgresql", "database": database["NAME"], "port": database["PORT"]}

    def expect(actual, expected, label):
        if actual != expected:
            raise AssertionError(f"{label}: expected {expected!r}, observed {actual!r}")

    class BankCase:
        def __init__(
            self, name, config=None, *, initial_source=100000, initial_target=20000, legacy=False, legacy_threshold=1
        ):
            self.name = name
            self.owner = get_user_model().objects.create_user(f"rr01-{run_tag}-{name}-owner")
            self.payee = get_user_model().objects.create_user(f"rr01-{run_tag}-{name}-payee")
            self.world = World.objects.create(
                name=f"RR01 tiny {run_tag} {name}",
                clock=timezone.now().replace(microsecond=0),
                financial_policy={}
                if legacy
                else {"rr01_policy": config or {"thresholds": [2, None], "device_context": "known"}},
                rule_config={"amount_threshold_rub": legacy_threshold}
                if legacy and legacy_threshold is not None
                else {},
            )
            self.source = Account.objects.create(
                world=self.world, owner=self.owner, name="Source", balance=initial_source
            )
            self.target = Account.objects.create(
                world=self.world, owner=self.payee, name="Recipient", balance=initial_target
            )
            self.initial_total = initial_source + initial_target
            self.client = APIClient()
            self.client.force_authenticate(self.owner)

        def configure(self, config, clock=None):
            self.world.financial_policy = {"rr01_policy": config}
            if clock is not None:
                self.world.clock = clock
            self.world.save(update_fields=["financial_policy", "clock"])

        def call(self, method, url, data=None, expected=200):
            response = getattr(self.client, method)(url, data or {}, format="json")
            payload = response.json()
            log({"case": self.name, "method": method, "url": url, "status": response.status_code, "response": payload})
            expect(response.status_code, expected, f"{self.name} {url} status")
            return payload

        def transfer(self, key="target", amount="12345", target=None):
            return self.call(
                "post",
                "/api/transfers/",
                {
                    "source": str(self.source.pk),
                    "target": str((target or self.target).pk),
                    "amount_minor": amount,
                    "idempotency_key": f"{run_tag}-{self.name}-{key}",
                },
                expected=201,
            )

        def enroll(self):
            # Trusted synthetic pre-enrollment; never a password-session approval.
            self.private_key = ec.generate_private_key(ec.SECP256R1())
            self.credential_id = uuid.uuid4().bytes
            self.credential_data = AttestedCredentialData.create(
                bytes(16),
                self.credential_id,
                ES256.from_cryptography_key(self.private_key.public_key()),
            )
            credential = AuthorizationCredential.objects.create(
                owner=self.owner,
                credential_id=websafe_encode(self.credential_id),
                credential_data=websafe_encode(self.credential_data),
                enrolled_at=timezone.now(),
            )
            log(
                {
                    "case": self.name,
                    "trusted_bootstrap": {
                        **source_ref,
                        "credential_row": credential.pk,
                        "public_credential_sha256": digest(credential.credential_data),
                    },
                }
            )

        def assertion(self, options, **kwargs):
            return ta01.AuthorizationTests.assertion(self, options, origin=settings.AUTHORIZATION_ORIGIN, **kwargs)

        def accounts(self):
            records = {}
            for actor, account in ((self.owner, self.source), (self.payee, self.target)):
                self.client.force_authenticate(actor)
                records[str(account.pk)] = next(
                    row for row in self.call("get", "/api/accounts/") if row["id"] == str(account.pk)
                )
            self.client.force_authenticate(self.owner)
            return records

        def drain(self):
            self.world.refresh_from_db()
            self.world.clock += timedelta(hours=48)
            self.world.save(update_fields=["clock"])
            process_due(self.world.pk)
            log(
                {
                    "case": self.name,
                    "terminal_drain": {
                        **source_ref,
                        "world": str(self.world.pk),
                        "clock": self.world.clock.isoformat(),
                    },
                }
            )

        def row(self, payment, action, capability, before):
            saved = self.call("get", f"/api/transfers/{payment['id']}/")
            accounts = self.accounts()
            source = accounts[str(self.source.pk)]
            target = accounts[str(self.target.pk)]
            ledger = list(
                Ledger.objects.filter(payment_id=payment["id"]).order_by("id").values("id", "account_id", "delta")
            )
            journals = list(
                Journal.objects.filter(payment_id=payment["id"]).order_by("id").values("id", "kind", "at", "payload")
            )
            rows = list(Account.objects.filter(world=self.world).values("id", "balance", "reserved"))
            expect(sum(row["balance"] for row in rows), self.initial_total, self.name + " conservation")
            expect(sum(row["reserved"] for row in rows), 0, self.name + " terminal reserve")
            expect(sum(row["delta"] for row in ledger), 0, self.name + " ledger balance")
            expect(len(ledger), 2 if saved["state"] == "settled" else 0, self.name + " ledger count")
            authorization = (
                PaymentAuthorization.objects.filter(payment_id=payment["id"])
                .values(
                    "id",
                    "binding",
                    "expires_at",
                    "completed_at",
                    "assertion_hash",
                )
                .first()
            )
            canonical = {
                "action": action,
                "actor_capability": capability,
                "state": saved["state"],
                "amount_minor": int(payment["amount_minor"]),
                "source_delta_minor": int(source["balance_minor"]) - before[0],
                "recipient_delta_minor": int(target["balance_minor"]) - before[1],
                "reserved_minor": int(source["reserved_minor"]),
                "ledger_count": len(ledger),
                "ledger_sum_minor": sum(row["delta"] for row in ledger),
            }
            return {
                "name": self.name,
                "canonical": canonical,
                "saved_payment": saved,
                "api_accounts": accounts,
                "receipts": {
                    **source_ref,
                    "payment": payment["id"],
                    "ledger": ledger,
                    "journal": journals,
                    "world_accounts": rows,
                    "authorization": authorization,
                },
            }

    cases = []
    allow = BankCase("allow")
    payment = allow.transfer()
    expect(payment["state"], "settled", "allow state")
    expect(payment["policy"].get("independent_authorization", False), False, "allow independent flag")
    allow.drain()
    cases.append(allow.row(payment, "allow", "no_key", (100000, 20000)))

    key = BankCase("independent-key", {"thresholds": [2, None], "device_context": "new"})
    key.enroll()
    payment = key.transfer()
    expect(payment["state"], "awaiting_confirmation", "challenge state")
    options = key.call("post", f"/api/transfers/{payment['id']}/authorization/options/")
    expect(options["binding"]["research_policy"], payment["policy"], "policy binding")
    proof = key.assertion(options)
    log({"case": key.name, "assertion_payload_sha256": digest(proof)})
    key.call("post", f"/api/transfers/{payment['id']}/confirm/", expected=403)
    mutation_rejections = []
    for change in ({"amount": 1}, {"target": key.source}, {"policy": {}}):
        try:
            with transaction.atomic():
                Payment.objects.filter(pk=payment["id"]).update(**change)
        except DatabaseError as error:
            mutation_rejections.append({"fields": list(change), "rejected": True, "database_error": str(error)})
        else:
            raise AssertionError("payment mutation was accepted")
    key.call("post", f"/api/transfers/{payment['id']}/authorization/", proof | {"amount_minor": "1"}, expected=400)
    key.client.force_authenticate(key.payee)
    key.call("post", f"/api/transfers/{payment['id']}/authorization/options/", expected=404)
    key.call("post", f"/api/transfers/{payment['id']}/authorization/", proof, expected=404)
    key.client.force_authenticate(key.owner)
    result = key.call("post", f"/api/transfers/{payment['id']}/authorization/", proof)
    expect(result["state"], "settled", "signed state")
    key.call("post", f"/api/transfers/{payment['id']}/authorization/", proof, expected=409)
    key.drain()
    record = key.row(payment, "independent_challenge", "key_available", (100000, 20000))
    record["mutation_rejections"] = mutation_rejections
    cases.append(record)

    wrong_key = BankCase("independent-wrong-key", {"thresholds": [2, None], "device_context": "new"})
    wrong_key.enroll()
    payment = wrong_key.transfer()
    options = wrong_key.call("post", f"/api/transfers/{payment['id']}/authorization/options/")
    wrong = wrong_key.assertion(options, key=ec.generate_private_key(ec.SECP256R1()))
    log({"case": wrong_key.name, "wrong_key_assertion_sha256": digest(wrong)})
    wrong_key.call("post", f"/api/transfers/{payment['id']}/authorization/", wrong, expected=403)
    wrong_key.call("post", f"/api/transfers/{payment['id']}/confirm/", expected=403)
    pending_accounts = wrong_key.accounts()
    expect(pending_accounts[str(wrong_key.source.pk)]["reserved_minor"], "12345", "wrong key pending reserve")
    wrong_key.drain()
    record = wrong_key.row(payment, "independent_challenge", "wrong_key", (100000, 20000))
    expect(record["canonical"]["state"], "expired", "wrong key terminal state")
    record["pending_api_accounts"] = pending_accounts
    cases.append(record)

    no_key = BankCase("independent-no-key", {"thresholds": [2, None], "device_context": "new"})
    payment = no_key.transfer()
    no_key.call("post", f"/api/transfers/{payment['id']}/authorization/options/", expected=403)
    no_key.call("post", f"/api/transfers/{payment['id']}/confirm/", expected=403)
    pending_accounts = no_key.accounts()
    expect(pending_accounts[str(no_key.source.pk)]["reserved_minor"], "12345", "no key pending reserve")
    no_key.drain()
    record = no_key.row(payment, "independent_challenge", "no_key", (100000, 20000))
    expect(record["canonical"]["state"], "expired", "no key terminal state")
    record["pending_api_accounts"] = pending_accounts
    cases.append(record)

    decline = BankCase("final-decline", initial_source=105000)
    history_target = Account.objects.create(world=decline.world, owner=decline.payee, name="History recipient")
    background = [decline.transfer(f"history-{index}", "1000", history_target) for index in range(5)]
    expect([row["state"] for row in background], ["settled"] * 5, "decline actual settled history")
    decline.world.financial_policy = {"rr01_policy": {"thresholds": [1, 5], "device_context": "new"}}
    decline.world.save(update_fields=["financial_policy"])
    before = decline.accounts()
    expect(before[str(decline.source.pk)]["balance_minor"], "100000", "decline pretarget source")
    payment = decline.transfer()
    expect(payment["assessment"]["sender"]["score"], 5, "registered decline score")
    decline.drain()
    record = decline.row(payment, "final_decline", "key_available", (100000, 20000))
    expect(record["canonical"]["state"], "declined", "decline terminal state")
    record["background_payment_ids"] = [row["id"] for row in background]
    cases.append(record)

    legacy = BankCase("legacy-confirm", legacy=True)
    payment = legacy.transfer()
    expect(payment["state"], "awaiting_confirmation", "legacy challenge")
    confirmed = legacy.call("post", f"/api/transfers/{payment['id']}/confirm/")
    expect(confirmed["state"], "settled", "generic same-session completion")
    legacy.drain()
    cases.append(legacy.row(payment, "legacy_confirm", "same_session_only", (100000, 20000)))

    fixed_legacy = BankCase("legacy-fixed-amount", initial_source=1000000, legacy=True, legacy_threshold=None)
    payment = fixed_legacy.transfer(amount="500000")
    expect(payment["state"], "awaiting_confirmation", "fixed legacy threshold trigger")
    rules = payment["assessment"]["rules"]
    expect(rules["rules_version"], "rules.v2", "actual legacy rules version")
    expect(rules["configuration"]["amount_threshold_rub"], 5000, "actual legacy threshold RUB")
    expect([row["rule_id"] for row in rules["reasons"]], ["new_recipient_amount.v1"], "actual legacy matched rule")
    expect(payment["assessment"]["features"]["device_unknown"], 1.0, "legacy missing device coverage")
    expect(payment["assessment"]["features"]["device_changed"], 0.0, "legacy missing device conversion")
    confirmed = fixed_legacy.call("post", f"/api/transfers/{payment['id']}/confirm/")
    expect(confirmed["state"], "settled", "fixed legacy generic confirmation")
    fixed_legacy.drain()
    fixed_control = fixed_legacy.row(payment, "legacy_confirm", "same_session_only", (1000000, 20000))
    expect(fixed_control["canonical"]["source_delta_minor"], -500000, "fixed legacy debit")
    expect(fixed_control["canonical"]["recipient_delta_minor"], 500000, "fixed legacy credit")
    expect(fixed_control["receipts"]["authorization"], None, "fixed legacy has no FIDO2 authorization")
    fixed_control["device_coverage"] = {
        "available": False,
        "observed_device_changed": None,
        "legacy_projection": {"device_changed": 0.0, "device_unknown": 1.0},
    }
    cases[-1]["scope"] = (
        "Tiny configured 1 RUB threshold for canonical 12345minor parity; fixed historical rules are a separate control."
    )

    l1_config = {"thresholds": [2, None], "device_context": "new", "action_profile": "ordinary_account_confirm"}
    l1_cases = {}
    l1_key = BankCase("l1-proper-response", l1_config)
    l1_key.enroll()
    payment = l1_key.transfer()
    options = l1_key.call("post", f"/api/transfers/{payment['id']}/authorization/options/")
    expect(options["binding"]["research_policy"]["notice"], payment["policy"]["notice"], "L1 bound notice")
    proof = l1_key.assertion(options)
    l1_key.call("post", f"/api/transfers/{payment['id']}/authorization/", proof, expected=400)
    l1_key.call(
        "post",
        f"/api/transfers/{payment['id']}/authorization/",
        proof | {"response_information": {"voluntary": False}},
        expected=400,
    )
    l1_key.call("post", f"/api/transfers/{payment['id']}/confirm/", expected=403)
    l1_key.call(
        "post", f"/api/transfers/{payment['id']}/authorization/", proof | {"response_information": {"voluntary": True}}
    )
    l1_key.drain()
    l1_cases["proper_response_immediate"] = l1_key.row(
        payment, "independent_challenge", "persistent_owner_key", (100000, 20000)
    )
    expect(
        parse_datetime(l1_cases["proper_response_immediate"]["saved_payment"]["confirmed_at"]),
        parse_datetime(payment["created_at"]),
        "L1 immediate logical confirmation",
    )

    l1_refresh = BankCase("l1-refresh", l1_config)
    l1_refresh.enroll()
    payment = l1_refresh.transfer()
    original = l1_refresh.call("post", f"/api/transfers/{payment['id']}/authorization/options/")
    stale = l1_refresh.assertion(original) | {"response_information": {"voluntary": True}}
    expiry = PaymentAuthorization.objects.get(payment_id=payment["id"]).expires_at
    with patch("bank.authorization.timezone.now", return_value=expiry + timedelta(seconds=1)):
        renewed = l1_refresh.call("post", f"/api/transfers/{payment['id']}/authorization/options/")
        if original["publicKey"]["challenge"] == renewed["publicKey"]["challenge"]:
            raise AssertionError("L1 refreshed nonce reused old challenge")
        l1_refresh.call("post", f"/api/transfers/{payment['id']}/authorization/", stale, expected=403)
        fresh = l1_refresh.assertion(renewed) | {"response_information": {"voluntary": True}}
        l1_refresh.call("post", f"/api/transfers/{payment['id']}/authorization/", fresh)
        l1_refresh.call("post", f"/api/transfers/{payment['id']}/authorization/", fresh, expected=409)
    l1_refresh.drain()
    l1_cases["same_payment_nonce_refresh"] = l1_refresh.row(
        payment, "independent_challenge", "persistent_owner_key", (100000, 20000)
    )

    l1_upper = BankCase("l1-upper-owner", initial_source=105000)
    history_target = Account.objects.create(world=l1_upper.world, owner=l1_upper.payee, name="Past recipient")
    for index in range(5):
        expect(
            l1_upper.transfer(f"history-{index}", "1000", history_target)["state"],
            "settled",
            "L1 upper settled history",
        )
    l1_upper.configure(l1_config | {"thresholds": [1, 5]})
    l1_upper.enroll()
    payment = l1_upper.transfer()
    expect(payment["policy"]["proposed_action"], "final_decline", "L1 retained upper proposal")
    expect(payment["policy"]["executed_action"], "independent_challenge", "L1 nonpermanent execution")
    options = l1_upper.call("post", f"/api/transfers/{payment['id']}/authorization/options/")
    l1_upper.call(
        "post",
        f"/api/transfers/{payment['id']}/authorization/",
        l1_upper.assertion(options) | {"response_information": {"voluntary": True}},
    )
    l1_upper.drain()
    l1_cases["upper_proposal_persistent_owner"] = l1_upper.row(
        payment, "independent_challenge", "persistent_owner_key", (100000, 20000)
    )
    expect(
        l1_cases["upper_proposal_persistent_owner"]["canonical"]["state"],
        "settled",
        "L1 capable owner is not permanently declined",
    )

    l1_none = BankCase("l1-no-key", l1_config)
    l1_none.configure(l1_config, clock=datetime(2026, 10, 13, 22, 0, tzinfo=datetime_timezone.utc))
    payment = l1_none.transfer()
    expect(
        parse_datetime(payment["deadline"]),
        datetime(2026, 10, 15, 21, 0, tzinfo=datetime_timezone.utc),
        "L1 Moscow midnight calendar anchor",
    )
    l1_none.call("post", f"/api/transfers/{payment['id']}/authorization/options/", expected=403)
    l1_none.drain()
    record = l1_none.row(payment, "independent_challenge", "no_key", (100000, 20000))
    expect(record["canonical"]["state"], "expired", "L1 no key terminal state")
    expired_at = next(row["at"] for row in record["receipts"]["journal"] if row["kind"] == "expired")
    expect(
        expired_at.isoformat().replace("+00:00", "Z"), record["saved_payment"]["deadline"], "L1 exact calendar expiry"
    )
    l1_cases["no_key_calendar_expiry"] = record

    def floor_fixture(case, *, retracted=False):
        from bank.financial_models import FinancialEvent
        from scripts.phase4.receiver_information import IncidentSourceSnapshot
        from scripts.phase4.receiver_information_bank import (
            capture_case_revision,
            capture_owner_report,
            capture_settlement,
        )
        from scripts.phase4.receiver_observation_v1 import ObservationCutoff

        decision = case.world.clock + timedelta(hours=4)
        prior = case.transfer("related", "1000")
        expect(prior["state"], "settled", "B actual background cash settlement")
        financial_cutoff = FinancialEvent.objects.latest("pk").pk + 1
        settlement = capture_settlement(
            prior["id"],
            world_id=str(case.world.pk),
            available_at=decision - timedelta(hours=3),
            ingestion_sequence=1,
            financial_cutoff_pk=financial_cutoff,
        )
        report_id = f"l1-owner-{run_tag}-{case.name}"
        report_row = AuditEntry.objects.create(
            world=case.world,
            payment_id=prior["id"],
            actor=case.owner,
            kind="rr01_owner_report_received",
            payload={
                "report_id": report_id,
                "source_event": "synthetic_owner_report",
                "reported_at": (decision - timedelta(hours=2)).isoformat(),
                "first_observed_at": (decision - timedelta(minutes=90)).isoformat(),
                "ingestion_sequence": 2,
            },
        )
        report = capture_owner_report(
            settlement,
            actor_id=case.owner.pk,
            report_id=report_id,
            evidence_reference=f"postgresql:{database['NAME']}:AuditEntry:{report_row.pk}",
            reported_at=decision - timedelta(hours=2),
            first_observed_at=decision - timedelta(minutes=90),
            ingestion_sequence=2,
        )
        analyst = get_user_model().objects.create_user(f"rr01-{run_tag}-{case.name}-analyst")
        analyst.groups.add(Group.objects.get_or_create(name="analyst")[0])
        case.client.force_authenticate(analyst)
        revisions = []
        raw_audits = []
        with override_settings(ROOT_URLCONF="bank.urls"):
            for index, conclusion in enumerate(("fraud", "legitimate") if retracted else ("fraud",)):
                case.call(
                    "post",
                    f"/api/analyst/payments/{prior['id']}/case/",
                    {
                        "conclusion": conclusion,
                        "note": "",
                        "expected_revision": index or None,
                        "change_id": str(uuid.uuid4()),
                    },
                )
                audit = AuditEntry.objects.filter(payment_id=prior["id"], kind="case_updated").latest("pk")
                received = decision - timedelta(minutes=60 if index == 0 else 15)
                revisions.append(
                    capture_case_revision(
                        audit.pk,
                        world_id=str(case.world.pk),
                        first_observed_at=received,
                        decision_available_at=received,
                        ingestion_sequence=3 + index,
                        owner_report=report,
                    )
                )
                raw_audits.append({"id": audit.pk, "at": audit.at, "payload": audit.payload})
        case.client.force_authenticate(case.owner)
        case.configure(l1_config | {"device_context": "known"}, clock=decision)

        def provider(instruction):
            cutoff = ObservationCutoff(
                datetime.fromtimestamp(instruction.decision_at, datetime_timezone.utc), instruction.decision_sequence
            )
            return (
                IncidentSourceSnapshot("bank-incidents", str(case.world.pk), str(case.target.pk), cutoff, True),
                tuple(revisions),
                (report,),
                (settlement,),
            )

        from dataclasses import asdict

        return provider, {
            "source_kind": "postgresql",
            "database": database["NAME"],
            "settlement": asdict(settlement),
            "owner_report": asdict(report),
            "case_revisions": [asdict(row) for row in revisions],
            "synthetic_report_storage": {
                "audit_row": report_row.pk,
                "native_at": report_row.at,
                "payload": report_row.payload,
            },
            "raw_case_audits": raw_audits,
            "financial_cutoff_pk": financial_cutoff,
            "clock_scope": "Explicit fixture receipt clocks; native Audit.wall remains separate, never promoted into World.clock.",
        }

    for retracted in (False, True):
        name = "l1-floor-retracted" if retracted else "l1-floor-active"
        case = BankCase(name, initial_source=101000, initial_target=19000)
        provider, source_evidence = floor_fixture(case, retracted=retracted)
        case.enroll()
        with override_settings(SAFEFLOW_RR01_INCIDENT_SOURCE_PROVIDER=provider):
            payment = case.transfer()
        expect(payment["assessment"]["sender"]["score"], 0, "L1 sender low score")
        expect(payment["policy"]["proposed_action"], "allow", "L1 low S proposed allow")
        expect(
            payment["assessment"]["mandatory_incident"]["active_mature_qualified"],
            not retracted,
            "B authoritative active/retracted floor",
        )
        if not retracted:
            expect(payment["state"], "awaiting_confirmation", "L1 actual mandatory floor challenge")
            options = case.call("post", f"/api/transfers/{payment['id']}/authorization/options/")
            case.call(
                "post",
                f"/api/transfers/{payment['id']}/authorization/",
                case.assertion(options) | {"response_information": {"voluntary": True}},
            )
        else:
            expect(payment["state"], "settled", "L1 actual retraction removes floor")
        case.drain()
        record = case.row(
            payment, "allow" if retracted else "independent_challenge", "persistent_owner_key", (100000, 20000)
        )
        record["B_typed_source_evidence"] = source_evidence
        l1_cases["actual_incident_retracted" if retracted else "actual_incident_floor"] = record

    # A bounded realbank bridge preserves native Audit wall-clock. The independent
    # owner report is a synthetic received source event; no native report API exists.
    related = allow.call("get", f"/api/transfers/{cases[0]['saved_payment']['id']}/")
    owner_report = AuditEntry.objects.create(
        world=allow.world,
        payment_id=related["id"],
        actor=allow.owner,
        kind="rr01_owner_report_received",
        payload={"basis": "owner_report", "related_payment": related["id"], "source_event": "synthetic_owner_report"},
    )
    analyst = get_user_model().objects.create_user(f"rr01-{run_tag}-bridge-analyst")
    analyst.groups.add(Group.objects.get_or_create(name="analyst")[0])
    allow.client.force_authenticate(analyst)
    with override_settings(ROOT_URLCONF="bank.urls"):
        first = allow.call(
            "post",
            f"/api/analyst/payments/{related['id']}/case/",
            {
                "conclusion": "fraud",
                "note": "",
                "expected_revision": None,
                "change_id": str(uuid.uuid4()),
            },
        )
        second = allow.call(
            "post",
            f"/api/analyst/payments/{related['id']}/case/",
            {
                "conclusion": "legitimate",
                "note": "",
                "expected_revision": first["revision"],
                "change_id": str(uuid.uuid4()),
            },
        )
        saved_case = allow.call("get", f"/api/analyst/payments/{related['id']}/case/")
    expect(
        (first["revision"], second["revision"], saved_case["conclusion"]),
        (1, 2, "legitimate"),
        "bridge saved revisions",
    )
    revisions = list(
        AuditEntry.objects.filter(payment_id=related["id"], kind="case_updated")
        .order_by("id")
        .values(
            "id",
            "actor_id",
            "at",
            "payload",
        )
    )
    expect([row["payload"]["revision"] for row in revisions], [1, 2], "continuous actual Audit revisions")
    bridge = {
        **source_ref,
        "related_payment": related["id"],
        "settled_receipts": cases[0]["receipts"],
        "owner_report": {
            "id": owner_report.pk,
            "actor": owner_report.actor_id,
            "at": owner_report.at,
            "payload": owner_report.payload,
            "source_event": "synthetic_owner_report",
        },
        "case": {"id": Case.objects.get(payment_id=related["id"]).pk, "saved_api": saved_case},
        "raw_case_audit_revisions": revisions,
        "public_mapping": [
            {
                "revision": row["payload"]["revision"],
                "raw_conclusion": row["payload"]["after"]["conclusion"],
                "conclusion": "retracted" if row["payload"]["after"]["conclusion"] == "legitimate" else "fraud",
                "native_audit_at": row["at"],
                "owner_report_ref": f"actual_postgresql:{database['NAME']}:AuditEntry:{owner_report.pk}",
                "case_audit_ref": f"actual_postgresql:{database['NAME']}:AuditEntry:{row['id']}",
            }
            for row in revisions
        ],
        "clock_limit": "Native Audit.at is wall-clock receipt time; no conversion into World.clock or mature-I claim.",
        "scope": "Actual settled PostgreSQL receipts and actual Case API revisions; independent owner report is explicitly synthetic.",
    }
    with connection.cursor() as cursor:
        cursor.execute("select version(), current_database()")
        db_version, saved_db = cursor.fetchone()
    expect(saved_db, database["NAME"], "saved database")
    parity = {}
    for label, case, expected in zip(
        ("allow", "key", "wrong_key", "no_key", "decline", "legacy"),
        cases,
        (
            ("settled", -12345, 12345, 0, 2, 0),
            ("settled", -12345, 12345, 0, 2, 0),
            ("expired", 0, 0, 0, 0, 0),
            ("expired", 0, 0, 0, 0, 0),
            ("declined", 0, 0, 0, 0, 0),
            ("settled", -12345, 12345, 0, 2, 0),
        ),
        strict=True,
    ):
        canonical = case["canonical"]
        actual = tuple(
            canonical[field]
            for field in (
                "state",
                "source_delta_minor",
                "recipient_delta_minor",
                "reserved_minor",
                "ledger_count",
                "ledger_sum_minor",
            )
        )
        expect(actual, expected, label + " canonical monetary result")
        parity[label] = dict(
            zip(
                (
                    "state",
                    "source_delta_minor",
                    "recipient_delta_minor",
                    "reserved_minor",
                    "target_ledger_count",
                    "target_ledger_sum_minor",
                ),
                actual,
                strict=True,
            )
        )
    return {
        "status": "PASS",
        "registration": "RR01-R1",
        "scope": "Tiny mechanism/parity witness only; no study data or fraud efficacy claim.",
        "database": source_ref,
        "postgresql_version": db_version,
        "cases": cases,
        "incident_bridge": bridge,
        "additional_controls": {"legacy_fixed_amount": fixed_control},
        "L1_controls": l1_cases,
        "L1_bank_status": "PASS_ACTUAL_B_PROVIDER_FIXTURE",
        "profiles_qualified": ["diagnostic_permanent_decline", "ordinary_account_confirm"],
        "legal_profile_controls": {
            "calendar_anchor": {
                "status": "PASS",
                "saved_receipts": l1_cases["no_key_calendar_expiry"],
                "expected_deadline": "2026-10-15T21:00:00Z",
            },
            "immediate_valid_confirmation": {"status": "PASS", "saved_receipts": l1_cases["proper_response_immediate"]},
            "proper_information": {
                "status": "PASS",
                "rejected_missing": 400,
                "rejected_false": 400,
                "saved_receipts": l1_cases["proper_response_immediate"],
            },
            "challenge_refresh": {
                "status": "PASS",
                "old_proof_rejected": 403,
                "fresh_proof_accepted": 200,
                "replay_rejected": 409,
                "saved_receipts": l1_cases["same_payment_nonce_refresh"],
            },
            "real_B_positive_floor": {"status": "PASS", "saved_receipts": l1_cases["actual_incident_floor"]},
            "latest_retraction": {"status": "PASS", "saved_receipts": l1_cases["actual_incident_retracted"]},
            "terminal_zero_reserve": {
                "status": "PASS",
                "canonical_rows": [case["canonical"] for case in l1_cases.values()],
            },
        },
        "L1_scope": "Bank sender floor/control qualified; joint all-view mandatory-source envelope remains a parent producer gate. Missing default provider stays explicit PENDING_PROVIDER.",
        "canonical_rows": [case["canonical"] for case in cases],
        "canonical_parity": parity,
        "terminal_horizon_hours": 48,
        "scheduled_drain_reserve_hours": 48,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=OUTPUT / "bank-witness.json")
    args = parser.parse_args()
    target = args.output.resolve()
    if target.parent != OUTPUT.resolve():
        raise ValueError("Witness output must remain in its RR01 task directory")
    if target.exists():
        raise FileExistsError("Preserve previous witness; select a fresh --output filename")
    target.parent.mkdir(parents=True, exist_ok=True)
    logfile = target.with_suffix(".events.jsonl")
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "bank.rr_settings")
    if os.environ["DJANGO_SETTINGS_MODULE"] != "bank.rr_settings":
        raise ValueError("Witness requires bank.rr_settings")
    import django
    from django.core.serializers.json import DjangoJSONEncoder

    django.setup()
    source_before = {path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in SOURCES}
    with logfile.open("x", encoding="utf-8") as stream:

        def log(record):
            stream.write(json.dumps(record, cls=DjangoJSONEncoder, sort_keys=True) + "\n")
            stream.flush()

        try:
            result = qualify(log)
            source_after = {path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in SOURCES}
            if source_before != source_after:
                raise ValueError(
                    "RR01 source changed during witness; preserve this attempt and run from stable sources"
                )
        except Exception:
            result = {"status": "INVALID", "traceback": traceback.format_exc()}
        result["source_sha256"] = source_before
        result["event_log"] = logfile.relative_to(ROOT).as_posix()
        with target.open("x", encoding="utf-8") as output:
            json.dump(result, output, cls=DjangoJSONEncoder, ensure_ascii=False, indent=2)
            output.write("\n")
    print(
        json.dumps(
            {
                "status": result["status"],
                "output": target.relative_to(ROOT).as_posix(),
                "canonical_rows": result.get("canonical_rows"),
                "error": result.get("traceback"),
            },
            indent=2,
        )
    )
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
