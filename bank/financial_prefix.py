"""Frozen, public-only native inputs for the unchanged B179 encoder."""

import json
import math
from hashlib import sha256
from pathlib import Path

from scripts.phase4.event_policy_projector import _at
from scripts.phase4.event_prefix_v2 import PREFIX_FEATURE_NAMES, project_prefix

SCHEMA = "financial-prefix179.v1"


def snapshot_hash(snapshot):
    return sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def capture_context(world, owner_id):
    """Materialize once under the caller's World/owner transaction locks.

    PKs bound the ordinary writer path, but are not commit timestamps. Saving
    these actual-visible envelopes also covers a lower-PK writer that commits
    after this read. No replay queries today's journal or account membership.
    """
    from bank.credit_models import CreditFacility, CreditInstruction
    from bank.financial_events import history
    from bank.models import Account, Payment

    prefix = history(world, owner_id, world.clock)
    attempted = {(row["account_id"], row["instruction_id"]) for row in prefix if row["kind"] == "attempt"}
    cash = Payment.objects.filter(world=world, source__owner_id=owner_id, refund_of__isnull=True).values_list(
        "source_id", "pk"
    )
    credit = CreditInstruction.objects.filter(facility__world=world, facility__owner_id=owner_id).values_list(
        "facility_id", "pk"
    )
    if any((str(account), str(instruction)) not in attempted for account, instruction in [*cash, *credit]):
        raise ValueError("financial_prefix_history_incomplete")
    observed = {(row["account_id"], row["instruction_id"], row["kind"]) for row in prefix}
    outgoing = Payment.objects.filter(world=world, source__owner_id=owner_id, refund_of__isnull=False).values_list(
        "source_id", "pk"
    )
    incoming = Payment.objects.filter(world=world, target__owner_id=owner_id, refund_of__isnull=False).values_list(
        "target_id", "pk"
    )
    required = [(str(account), str(pk), kind) for account, pk in outgoing for kind in ("refund", "cash_outflow")]
    required += [(str(account), str(pk), "cash_inflow") for account, pk in incoming]
    if any(key not in observed for key in required):
        raise ValueError("financial_prefix_history_incomplete")
    return {
        "schema": SCHEMA,
        "world_id": str(world.pk),
        "owner_id": str(owner_id),
        "history": [{**row, "world_id": str(world.pk)} for row in prefix],
        "owned_recipient_ids": sorted(
            str(pk) for pk in Account.objects.filter(world=world, owner_id=owner_id).values_list("pk", flat=True)
        ),
        # A facility has a different public ID from its associated cash account.
        "credit_account_ids": sorted(
            str(pk) for pk in CreditFacility.objects.filter(world=world, owner_id=owner_id).values_list("pk", flat=True)
        ),
        "coverage": "local_financial_journal",
    }


def project_snapshot(snapshot, expected_sha256):
    """Replay only saved observations; JSON null represents the canonical NaN."""
    if snapshot_hash(snapshot) != expected_sha256:
        raise ValueError("financial_snapshot_hash_mismatch")
    if snapshot.get("schema") != SCHEMA or snapshot.get("coverage") != "local_financial_journal":
        raise ValueError("financial_snapshot_schema_mismatch")
    candidate = snapshot["candidate"]
    if candidate.get("world_id") != snapshot["world_id"] or candidate.get("owner_id") != snapshot["owner_id"]:
        raise ValueError("financial_snapshot_scope_mismatch")
    cutoff = (_at(candidate["at"]), candidate["sequence"])
    ids = set()
    for row in snapshot["history"]:
        if row.get("world_id") != snapshot["world_id"] or row.get("owner_id") != snapshot["owner_id"]:
            raise ValueError("financial_snapshot_scope_mismatch")
        if (
            row["event_id"] in ids
            or row["sequence"] >= candidate["sequence"]
            or (_at(row["at"]), row["sequence"]) >= cutoff
        ):
            raise ValueError("financial_snapshot_cutoff_mismatch")
        ids.add(row["event_id"])
    vector = project_prefix(
        snapshot["history"],
        candidate,
        owned_recipient_ids=snapshot["owned_recipient_ids"],
        credit_account_ids=snapshot["credit_account_ids"],
    )
    return {
        name: None if math.isnan(value) else float(value)
        for name, value in zip(PREFIX_FEATURE_NAMES, vector, strict=True)
    }


def source_hashes():
    """Bind the adapter, encoder and native input/decision producers together."""
    root = Path(__file__).resolve().parent.parent
    paths = (
        "scripts/phase4/event_policy_projector.py",
        "scripts/phase4/event_prefix_v2.py",
        "bank/financial_prefix.py",
        "bank/financial_events.py",
        "bank/credit_policy.py",
        "bank/financial_deployment.py",
        "bank/financial_payments.py",
        "bank/services.py",
        "bank/credit_service.py",
        "bank/models.py",
        "bank/financial_models.py",
        "bank/credit_models.py",
        "bank/credit_engine.py",
        "safeflow/contracts.py",
        "bank/analyst.py",
    )
    return {path: sha256((root / path).read_bytes()).hexdigest() for path in paths}


def source_hash():
    return snapshot_hash(source_hashes())
