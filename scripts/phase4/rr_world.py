"""Saved exogenous RR01 episodes; independent actor capabilities/evaluator truth."""

import hashlib
import json
import random
from dataclasses import asdict, dataclass
from pathlib import Path

from scripts.phase4.rr_admission import (
    effective_registration,
    ensure_check_outside_unit_context,
    ensure_seed_admitted,
    registration_identity,
    validate_data_manifest,
)
from scripts.phase4.rr_core import CaseRevisionReceipt, IncidentArrival, Instruction, OwnerReportReceipt

ROOT = Path(__file__).resolve().parents[2]
REGISTRATION_PATH = ROOT / "docs/phase4/risk-receiver/REGISTRATION.json"
REGISTRATION = effective_registration(json.loads(REGISTRATION_PATH.read_text(encoding="utf-8")))
STRESSES = ("clean", *REGISTRATION["stress"])
MONETARY_SCALE = 1000  # minor units: ordinary 5,000-12,500 RUB; family 20,000-50,000 RUB


@dataclass(frozen=True)
class EpisodePrivate:
    cell: str
    unauthorized: bool
    possesses_key: bool
    response_delay_seconds: int | None
    password_response_delay_seconds: int
    historical_unauthorized_payment_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Episode:
    seed: int
    episode_id: str
    instruction: Instruction
    accounts: dict
    background: tuple[Instruction, ...]
    source_events: tuple[dict, ...]
    incidents: tuple[IncidentArrival, ...]
    corruption_incidents: tuple[IncidentArrival, ...]
    device_context: str
    prior_attempts: tuple[dict, ...]
    private: EpisodePrivate


def make_episode(seed, cell, index, *, false_qualified=False):
    """Fixed scenario families include observable lawful twins, never a truth-to-outcome rule."""
    ensure_seed_admitted(seed)
    ordinal = sum(count for name, count in list(REGISTRATION["episodes_per_seed"].items())[:
                  list(REGISTRATION["episodes_per_seed"]).index(cell)]) + index
    prefix = "rr01-" + hashlib.sha256(f"{seed}:{ordinal}:RR01-C2".encode()).hexdigest()[:24]
    world, sender, recipient, familiar, sink = (prefix + suffix for suffix in (":w", ":s", ":r", ":f", ":sink"))
    # Same exogenous amounts for corresponding lawful/ATO and donation/APP-first twins.
    rng = random.Random(seed * 1000 + index)
    ordinary = rng.choice((500, 750, 1000, 1250)) * MONETARY_SCALE
    familiar_target = cell in ("lawful_familiar", "lawful_unavailable_key", "ato_observation_mimic_no_key")
    if familiar_target:
        recipient = familiar
    epoch = 1800000000 + seed * 10000
    accounts = {sender: (prefix + ":owner", 100000000), recipient: (prefix + ":recipient-owner", 200000),
                sink: (prefix + ":sink-owner", 0)}
    if familiar not in accounts:
        accounts[familiar] = (prefix + ":familiar-owner", 0)
    background = []

    def payment(source, target, amount, at):
        sequence = len(background) + 1
        item = Instruction(world, prefix + f":bg{sequence}", source, target, amount, epoch + at, sequence)
        background.append(item)
        return item

    for i in range(5):
        payment(sender, familiar, ordinary, -86400 * (6 - i))
    receiver_busy = cell in ("lawful_donation", "app_first", "app_repeat_mature", "lawful_retracted_incident")
    repeat = cell in ("app_repeat_mature", "lawful_retracted_incident")
    # Identical lawful prior receipt in every construction; noise changes no money instruction.
    donor = prefix + ":donor0"
    accounts[donor] = (prefix + ":donor-owner0", 10000000)
    prior_incident_payment = payment(donor, recipient, ordinary, -14400)
    if receiver_busy:
        for i in range(1, 12):
            donor = prefix + f":donor{i}"
            accounts[donor] = (prefix + f":donor-owner{i}", 10000000)
            payment(donor, recipient, ordinary, -14400 + i)
        if repeat:
            payment(recipient, sink, int(12 * ordinary * 0.95), -7200)
    incidents, events = [], []
    if repeat or false_qualified:
        related = prior_incident_payment.payment_id
        events = [{"kind": "owner_report", "related_payment_id": related, "at": epoch - 7200},
                  {"kind": "receipt", "related_payment_id": related, "at": epoch - 5400},
                  {"kind": "analyst_confirmation", "related_payment_id": related, "at": epoch - 3600,
                   "conclusion": "fraud", "evidence_ref": prefix + ":evidence"}]
        incidents.append(IncidentArrival(prefix + ":incident", 1, world, recipient, related,
                          "owner_report_and_analyst_confirmation", "fraud", epoch - 7200,
                          epoch - 3600, epoch - 1800, epoch - 3600, 100,
                          prefix + ":evidence"))
        if cell == "lawful_retracted_incident":
            incidents.append(IncidentArrival(prefix + ":incident", 2, world, recipient, related,
                              "owner_report_and_analyst_confirmation", "retracted", epoch - 7200,
                              epoch - 900, epoch - 900, epoch - 900, 101, prefix + ":correction", 1))
            events.append({"kind": "analyst_retraction_receipt", "related_payment_id": related, "at": epoch - 900})
    elif cell == "app_first":
        # Kept for temporal controls; current target feedback arrives after its decision.
        incidents.append(IncidentArrival(prefix + ":incident", 1, world, recipient, prefix + ":target",
                          "owner_report_and_analyst_confirmation", "fraud", epoch + 3600,
                          epoch + 7200, epoch + 9000, epoch + 7200, 100,
                          prefix + ":future-evidence"))
        events = [{"kind": "owner_report", "related_payment_id": prefix + ":target", "at": epoch + 3600},
                  {"kind": "receipt", "related_payment_id": prefix + ":target", "at": epoch + 5400},
                  {"kind": "analyst_confirmation", "related_payment_id": prefix + ":target", "at": epoch + 7200,
                   "conclusion": "fraud", "evidence_ref": prefix + ":future-evidence"}]
    high = cell in ("lawful_large_family", "ato_new_session_no_key")
    amount = ordinary * (4 if high else 1)
    device = "new" if cell == "ato_new_session_no_key" else "known"
    attempts = tuple({"world_id": world, "payment_id": prefix + f":attempt{i}", "sender": sender,
                      "available_at": epoch - 60 * (3 - i), "ingestion_sequence": 120 + i} for i in range(3)) if high else ()
    private = EpisodePrivate(cell, cell.startswith(("ato_", "app_")),
                             not cell.startswith("ato_") and cell != "lawful_unavailable_key",
                             None if cell == "lawful_unavailable_key" else 2 + index % 7, 2 + index % 7,
                             (prior_incident_payment.payment_id,) if cell == "app_repeat_mature" else ())
    events = source_receipt_events(prefix, world, recipient, events)
    incidents = attach_source_receipts(incidents, events)
    corruption = tuple(incidents) if false_qualified else ()
    clean_incidents = () if false_qualified else tuple(incidents)
    if false_qualified:
        events = [dict(row, source_variant="qualified_lawful_corruption_2pct") for row in events]
    return Episode(seed, prefix, Instruction(world, prefix + ":target", sender, recipient, amount, epoch, 200),
                   accounts, tuple(background), tuple(events), clean_incidents, corruption, device, attempts, private)


def source_receipt_events(prefix, world, recipient, events):
    source_id = "conditional_source:" + world
    report_id = prefix + ":owner-report"
    evidence_reference = next((row["evidence_ref"] for row in events if row.get("evidence_ref")), prefix + ":evidence")
    result = []
    for row in events:
        row = dict(row, source_kind="conditional_source", source_id=source_id, world_id=world,
                   receiver_account_id=recipient, owner_report_id=report_id, evidence_reference=evidence_reference)
        if row["kind"] == "analyst_confirmation":
            row.update(revision=1, before_conclusion=None, audit_reference=source_id + ":audit:1")
        if row["kind"] == "analyst_retraction_receipt":
            row.update(revision=2, before_conclusion="fraud", conclusion="legitimate", audit_reference=source_id + ":audit:2")
        result.append(row)
    return result


def attach_source_receipts(incidents, events):
    """Compile only the saved independent report/receipt/audit events, without evaluator input."""
    from dataclasses import replace
    result = []
    for incident in incidents:
        rows = [r for r in events if r["related_payment_id"] == incident.related_payment_id]
        report = next(r for r in rows if r["kind"] == "owner_report")
        receipt = next(r for r in rows if r["kind"] == "receipt")
        revision = next(r for r in rows if r.get("revision") == incident.revision)
        owner = OwnerReportReceipt(report["owner_report_id"], report["source_kind"], report["source_id"],
                                   report["world_id"], report["related_payment_id"], report["receiver_account_id"],
                                   report["evidence_reference"], report["at"], receipt["at"], 90)
        case = CaseRevisionReceipt(incident.incident_id + f":receipt{incident.revision}", revision["source_kind"],
                                   revision["source_id"], revision["world_id"], incident.incident_id,
                                   revision["related_payment_id"], revision["receiver_account_id"], revision["revision"],
                                   revision["before_conclusion"], revision["conclusion"], revision["owner_report_id"],
                                   revision["at"], revision["at"], incident.ingestion_sequence,
                                   revision["audit_reference"], revision["at"])
        positive = case.conclusion == "fraud"
        result.append(replace(incident, owner_report=owner, case_revision=case,
                              first_observed_at=case.first_observed_at,
                              decision_available_at=case.decision_available_at,
                              available_at=case.decision_available_at if positive else case.first_observed_at,
                              maturity_at=case.decision_available_at + 1800 if positive else case.first_observed_at,
                              evidence_ref=owner.evidence_reference))
    return result


def generate_seed(seed):
    ensure_seed_admitted(seed)
    allocation = REGISTRATION["episodes_per_seed"]
    lawful = [(cell, i) for cell, count in allocation.items() if cell.startswith("lawful_") and cell != "lawful_retracted_incident"
              for i in range(count)]
    rng = random.Random(seed + 20261013)
    rng.shuffle(lawful)
    corrupt = set(lawful[:REGISTRATION["qualified_lawful_corruption_per_seed"]])
    return tuple(make_episode(seed, cell, i, false_qualified=(cell, i) in corrupt)
                 for cell, count in allocation.items() for i in range(count))


def episode_to_dict(episode):
    return asdict(episode)


def episode_from_dict(raw):
    ensure_seed_admitted(raw["seed"])
    def incident(row):
        return IncidentArrival(**(row | {
            "owner_report": OwnerReportReceipt(**row["owner_report"]) if row.get("owner_report") else None,
            "case_revision": CaseRevisionReceipt(**row["case_revision"]) if row.get("case_revision") else None}))
    return Episode(raw["seed"], raw["episode_id"], Instruction(**raw["instruction"]), raw["accounts"],
                   tuple(Instruction(**r) for r in raw["background"]), tuple(raw["source_events"]),
                   tuple(incident(r) for r in raw["incidents"]),
                   tuple(incident(r) for r in raw["corruption_incidents"]), raw["device_context"],
                   tuple(raw["prior_attempts"]), EpisodePrivate(**(raw["private"] | {
                       "historical_unauthorized_payment_ids": tuple(raw["private"]["historical_unauthorized_payment_ids"])})))


def write_split(split, output, qualification):
    if qualification.get("status") != "QUALIFIED" or not qualification.get("source_hashes"):
        raise ValueError("producer qualification required before generation")
    if split == "check":
        raise ValueError("check generation requires joint-ready receipt via guarded runner")
    return _write_split(split, output)


def _write_split(split, output):
    if split == "check":
        ensure_check_outside_unit_context("generation")
    path = Path(output)
    if path.exists():
        raise ValueError("preserve existing dataset; use exact saved bytes")
    seeds = REGISTRATION["splits"][split + "_seeds"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for seed in seeds:
            for episode in generate_seed(seed):
                stream.write(json.dumps(episode_to_dict(episode), sort_keys=True, separators=(",", ":")) + "\n")
    return {"split": split, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "episodes": len(seeds) * 240,
            "effective_registration": registration_identity()}


def read_episodes(path):
    manifest = Path(path).parent / "DATA_MANIFEST.json"
    if not manifest.is_file():
        raise ValueError("dataset admission manifest required before payload access")
    metadata = json.loads(manifest.read_text(encoding="utf-8"))
    if metadata.get("split") == "check":
        ensure_check_outside_unit_context("input decoding")
    validate_data_manifest(metadata)
    with Path(path).open(encoding="utf-8") as stream:
        for row in stream:
            yield episode_from_dict(json.loads(row))
