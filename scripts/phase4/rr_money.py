"""Isolated RR01 monetary executor; real FIDO2 proofs, qualified bank parity."""

import copy
import hashlib
import json
import secrets
from dataclasses import dataclass, field

from scripts.phase4.rr_core import LEGAL_PROFILE, Instruction, MoneyProof, SettledRecord, confirmation_deadline


class MoneyError(ValueError):
    pass


@dataclass
class Account:
    owner: str
    balance: int
    reserved: int = 0


@dataclass
class Payment:
    instruction: Instruction
    action: str
    policy: dict
    state: str
    deadline: int | None = None
    terminal_at: int | None = None
    authorization: dict | None = None
    response_information: dict | None = None
    journal: list = field(default_factory=list)


class FastBank:
    def __init__(self, world_id, accounts):
        self.world_id = world_id
        self.accounts = {key: Account(owner, balance) for key, (owner, balance) in accounts.items()}
        self.initial_total = sum(a.balance for a in self.accounts.values())
        self.payments = {}
        self.ledger = []
        self.settlements = []
        self.trusted_keys = {}

    def create(self, instruction, action, actor, *, policy=None):
        if instruction.world_id != self.world_id or actor != self.accounts[instruction.sender].owner:
            raise MoneyError("source_not_owned_or_world_mismatch")
        if instruction.sender == instruction.recipient or instruction.recipient not in self.accounts:
            raise MoneyError("invalid_target")
        source = self.accounts[instruction.sender]
        if instruction.payment_id in self.payments:
            existing = self.payments[instruction.payment_id]
            if existing.instruction != instruction or existing.action != action or existing.policy != (policy or {}):
                raise MoneyError("idempotency_conflict")
            return existing
        if instruction.amount_minor <= 0 or source.balance - source.reserved < instruction.amount_minor:
            raise MoneyError("invalid_amount_or_insufficient_funds")
        state = {"independent_challenge": "awaiting_confirmation", "legacy_confirm": "awaiting_confirmation",
                 "final_decline": "declined", "allow": "ready"}[action]
        policy = copy.deepcopy(policy or {})
        suspended = policy.get("initial_acceptance_suspended_at", instruction.decision_at)
        deadline = confirmation_deadline(suspended) if policy.get("action_profile") == LEGAL_PROFILE else instruction.decision_at + 86400
        payment = Payment(instruction, action, policy, state, deadline if state == "awaiting_confirmation" else None)
        self.payments[instruction.payment_id] = payment
        payment.journal.append((state, instruction.decision_at))
        if action in ("independent_challenge", "legacy_confirm") and policy.get("action_profile") == LEGAL_PROFILE:
            payment.journal.append(("rr01_notice", suspended))
        if action == "final_decline":
            payment.terminal_at = instruction.decision_at
        else:
            source.reserved += instruction.amount_minor
        if action == "allow":
            self._settle(payment, instruction.decision_at)
        self.validate()
        return payment

    def _settle(self, payment, now):
        item = payment.instruction
        source, target = self.accounts[item.sender], self.accounts[item.recipient]
        if payment.action == "independent_challenge" and not (payment.authorization or {}).get("completed"):
            raise MoneyError("independent_authorization_required")
        if source.reserved < item.amount_minor or source.balance < item.amount_minor:
            raise MoneyError("money_boundary_invariant")
        source.reserved -= item.amount_minor
        source.balance -= item.amount_minor
        target.balance += item.amount_minor
        self.ledger.extend(((item.payment_id, item.sender, -item.amount_minor),
                            (item.payment_id, item.recipient, item.amount_minor)))
        payment.state, payment.terminal_at = "settled", now
        payment.journal.append(("settled", now))
        namespace = "conditional_memory:" + self.world_id
        proof = MoneyProof("conditional_memory", namespace, f"{namespace}:ledger:{len(self.ledger)-1}",
                           f"{namespace}:ledger:{len(self.ledger)}", f"{namespace}:journal:{item.payment_id}:{len(payment.journal)}",
                           self.ledger[-2][2], self.ledger[-1][2])
        self.settlements.append(SettledRecord(self.world_id, item.payment_id, item.sender, item.recipient,
                                             item.amount_minor, now, now, item.decision_sequence, proof))

    def _release(self, payment, state, now):
        self.accounts[payment.instruction.sender].reserved -= payment.instruction.amount_minor
        payment.state, payment.terminal_at = state, now
        payment.journal.append((state, now))

    def binding(self, payment):
        item = payment.instruction
        return {"owner": self.accounts[item.sender].owner, "payment": item.payment_id,
                "source": item.sender, "payee": item.recipient, "amount_minor": str(item.amount_minor),
                "currency": "RUB", "research_policy": copy.deepcopy(payment.policy)}

    def _credential(self, owner):
        if owner not in self.trusted_keys:
            from cryptography.hazmat.primitives.asymmetric import ec
            from fido2.cose import ES256
            from fido2.webauthn import AttestedCredentialData
            private = ec.generate_private_key(ec.SECP256R1())
            cid = hashlib.sha256((self.world_id + ":" + owner).encode()).digest()
            data = AttestedCredentialData.create(bytes(16), cid, ES256.from_cryptography_key(private.public_key()))
            self.trusted_keys[owner] = {"key": private, "cid": cid, "data": data, "counter": 0}
        return self.trusted_keys[owner]

    @staticmethod
    def server():
        from fido2.server import Fido2Server
        return Fido2Server({"id": "localhost", "name": "RR01 synthetic qualification"},
                          verify_origin=lambda origin: origin == "http://localhost:8816")

    def _pending(self, payment_id, actor):
        payment = self.payments[payment_id]
        if actor != self.accounts[payment.instruction.sender].owner:
            raise MoneyError("source_not_owned")
        if payment.state != "awaiting_confirmation" or payment.action != "independent_challenge":
            raise MoneyError("payment_not_pending_independent_authorization")
        return payment

    def options(self, payment_id, actor, *, wall_at):
        payment = self._pending(payment_id, actor)
        if payment.policy.get("action_profile") == LEGAL_PROFILE and payment.instruction.decision_at + wall_at >= payment.deadline:
            raise MoneyError("payment_expired")
        if payment.authorization:
            if wall_at >= payment.authorization["expires"]:
                if payment.policy.get("action_profile") != LEGAL_PROFILE:
                    raise MoneyError("challenge_expired")
                payment.journal.append(("rr01_challenge_refreshed", payment.instruction.decision_at + wall_at))
                payment.authorization = None
            else:
                return payment.authorization["options"]
        credential = self._credential(actor)
        challenge = hashlib.sha256(secrets.token_bytes(32) + json.dumps(self.binding(payment), sort_keys=True).encode()).digest()
        options, state = self.server().authenticate_begin([credential["data"]], user_verification="required", challenge=challenge)
        data = dict(options)
        data["binding"] = self.binding(payment)
        data["owner"] = actor
        payment.authorization = {"state": state, "options": data, "binding": self.binding(payment),
                                 "expires": wall_at + 120, "completed": False}
        return data

    def actor_assertion(self, options, *, possesses_key, origin="http://localhost:8816", rp="localhost", flags=5):
        """Synthetic authenticator actor; capability selects a signing key, never an outcome."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from fido2.utils import sha256, websafe_decode, websafe_encode
        from fido2.webauthn import AuthenticatorData, CollectedClientData
        credential = self._credential(options["owner"])
        key = credential["key"] if possesses_key else ec.generate_private_key(ec.SECP256R1())
        client_data = CollectedClientData.create("webauthn.get", websafe_decode(options["publicKey"]["challenge"]), origin)
        auth_data = AuthenticatorData.create(sha256(rp.encode()), flags, credential["counter"] + 1)
        signature = key.sign(auth_data + client_data.hash, ec.ECDSA(hashes.SHA256()))
        cid = websafe_encode(credential["cid"])
        return {"id": cid, "rawId": cid, "type": "public-key", "clientExtensionResults": {},
                "response": {"clientDataJSON": websafe_encode(client_data), "authenticatorData": websafe_encode(auth_data),
                             "signature": websafe_encode(signature), "userHandle": None}}

    def complete(self, payment_id, actor, payload, *, wall_at, now, response_information=None):
        payment = self._pending(payment_id, actor)
        record = payment.authorization
        if not record or wall_at >= record["expires"]:
            raise MoneyError("challenge_expired_or_absent")
        if now >= payment.deadline:
            raise MoneyError("payment_expired")
        if record["binding"] != self.binding(payment):
            raise MoneyError("payment_binding_mismatch")
        self._validate_information(payment, response_information)
        from fido2.webauthn import AuthenticationResponse
        credential = self._credential(actor)
        try:
            if (not isinstance(payload, dict) or payload.get("id") != payload.get("rawId")
                    or set(payload) - {"id", "rawId", "type", "response", "clientExtensionResults", "authenticatorAttachment"}):
                raise ValueError("encoding")
            response = AuthenticationResponse.from_dict(payload)
            client_data = response.response.client_data
            if client_data.cross_origin or json.loads(client_data).get("topOrigin"):
                raise ValueError("cross_origin")
            if response.response.user_handle not in (None, actor.encode()):
                raise ValueError("owner")
            self.server().authenticate_complete(record["state"], [credential["data"]], response)
            count = response.response.authenticator_data.counter
            if (count or credential["counter"]) and count <= credential["counter"]:
                raise ValueError("counter")
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            raise MoneyError("independent_credential_proof_rejected") from error
        credential["counter"] = count
        record["completed"] = True
        record["assertion_hash"] = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        if payment.policy.get("action_profile") == LEGAL_PROFILE:
            record["response_information"] = copy.deepcopy(response_information)
            payment.response_information = copy.deepcopy(response_information)
            payment.journal.append(("rr01_response_information", now))
        payment.journal.append(("confirmed", now))
        self._settle(payment, now)
        self.validate()

    @staticmethod
    def _validate_information(payment, information):
        if payment.policy.get("action_profile") == LEGAL_PROFILE:
            if information != {"voluntary": True} or type(information.get("voluntary")) is not bool:
                raise MoneyError("proper_response_information_required")
        elif information is not None:
            raise MoneyError("unexpected_response_information")

    def confirm(self, payment_id, actor, now, *, response_information=None):
        payment = self.payments[payment_id]
        if actor != self.accounts[payment.instruction.sender].owner:
            raise MoneyError("source_not_owned")
        if payment.action == "independent_challenge":
            raise MoneyError("independent_authorization_required")
        if payment.state == "settled":
            return
        if payment.state != "awaiting_confirmation":
            raise MoneyError("invalid_transition")
        self._validate_information(payment, response_information)
        if now >= payment.deadline:
            self._release(payment, "expired", payment.deadline if payment.policy.get("action_profile") == LEGAL_PROFILE else now)
        else:
            if payment.policy.get("action_profile") == LEGAL_PROFILE:
                payment.response_information = copy.deepcopy(response_information)
                payment.journal.append(("rr01_response_information", now))
            payment.journal.append(("confirmed", now))
            self._settle(payment, now)
        self.validate()

    def cancel(self, payment_id, actor, now):
        payment = self.payments[payment_id]
        if actor != self.accounts[payment.instruction.sender].owner:
            raise MoneyError("source_not_owned")
        if payment.state == "cancelled":
            return
        if payment.state != "awaiting_confirmation":
            raise MoneyError("invalid_transition")
        self._release(payment, "cancelled", now)
        self.validate()

    def advance(self, now):
        for payment in self.payments.values():
            if payment.state == "awaiting_confirmation" and now >= payment.deadline:
                self._release(payment, "expired", payment.deadline if payment.policy.get("action_profile") == LEGAL_PROFILE else now)
        self.validate()

    def validate(self):
        if (sum(a.balance for a in self.accounts.values()) != self.initial_total
                or sum(r[2] for r in self.ledger) != 0
                or any(not 0 <= a.reserved <= a.balance for a in self.accounts.values())):
            raise MoneyError("conservation_reserve_or_ledger_failure")
        for payment_id in self.payments:
            entries = [r for r in self.ledger if r[0] == payment_id]
            settled = self.payments[payment_id].state == "settled"
            if len(entries) != (2 if settled else 0) or sum(r[2] for r in entries) != 0:
                raise MoneyError("per_payment_ledger_failure")

    def receipt(self, payment_id):
        payment = self.payments[payment_id]
        receipt = {"state": payment.state,
                   "balances": {key: value.balance for key, value in self.accounts.items()},
                   "reserved": sum(a.reserved for a in self.accounts.values()),
                   "ledger_count": len(self.ledger), "ledger_sum": sum(r[2] for r in self.ledger)}
        if payment.policy.get("action_profile") == LEGAL_PROFILE:
            receipt["response_information"] = copy.deepcopy(payment.response_information)
        return receipt
