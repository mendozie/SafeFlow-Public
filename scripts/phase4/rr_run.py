"""RR01 terminal paired runner and guarded split execution."""

import hashlib
import json
import time
from collections import Counter
from contextlib import nullcontext
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from scripts.phase4.rr_admission import ensure_check_outside_unit_context, ensure_seed_admitted, validate_data_manifest
from scripts.phase4.rr_core import (
    DIAGNOSTIC_PROFILE,
    LEGAL_PROFILE,
    AttemptRecord,
    Coverage,
    SenderObservation,
    apply_action_profile,
    public_decision,
)
from scripts.phase4.rr_money import FastBank, MoneyError
from scripts.phase4.rr_world import STRESSES, attach_source_receipts, read_episodes


def episode_view(episode, stress):
    incidents = episode.incidents
    events = [dict(r) for r in episode.source_events if not r.get("source_variant")
              or r["source_variant"] == stress]
    if stress == "qualified_lawful_corruption_2pct":
        incidents = incidents + episode.corruption_incidents
    if stress == "incident_delayed_24h":
        events = [dict(r, at=r["at"] + 86400) if r["kind"] in ("receipt", "analyst_confirmation", "analyst_retraction_receipt")
                  else r for r in events]
    if stress == "retracted_before_decision":
        prior = list(incidents)
        for row in incidents:
            if (row.conclusion == "fraud" and row.related_payment_id != episode.instruction.payment_id
                    and not any(r.incident_id == row.incident_id and r.revision == 2 for r in incidents)):
                event = next(r for r in events if r.get("revision") == 1 and r["related_payment_id"] == row.related_payment_id)
                events.append(dict(event, kind="analyst_retraction_receipt", revision=2, before_conclusion="fraud",
                                   conclusion="legitimate", at=episode.instruction.decision_at - 900,
                                   audit_reference=event["source_id"] + ":stress-audit:2"))
                prior.append(replace(row, revision=2, supersedes_revision=1, conclusion="retracted", ingestion_sequence=101))
        incidents = tuple(prior)
    incidents = tuple(attach_source_receipts(incidents, events))
    coverage = Coverage(False, False) if stress == "recipient_feed_missing" else Coverage()
    context = "unknown" if stress == "device_context_unknown" else episode.device_context
    return incidents, coverage, context, tuple(events)


def legacy_decision(instruction, bank, context):
    """Preserved rules.v2/FeatureState path; original bank event lacks device context."""
    from safeflow.contracts import Money, ObservedEvent
    from safeflow.features import FeatureState
    from safeflow.rules import evaluate_rules
    history = FeatureState()
    items = sorted([p.instruction for p in bank.payments.values()] + [instruction],
                   key=lambda r: (r.decision_at, r.decision_sequence))
    recipients = set()
    row = None
    for seq, item in enumerate(items, 1):
        is_new = (item.sender, item.recipient) not in recipients
        event = ObservedEvent(stream_id=uuid5(NAMESPACE_URL, item.world_id), event_id=uuid5(NAMESPACE_URL, item.payment_id),
                              source_account_id=uuid5(NAMESPACE_URL, item.sender),
                              target_account_id=uuid5(NAMESPACE_URL, item.recipient), event_seq=seq,
                              occurred_at=datetime.fromtimestamp(item.decision_at, UTC),
                              money=Money(amount_minor=str(item.amount_minor)), recipient_new=is_new,
                              device_changed=None)
        row = history.observe(event)
        recipients.add((item.sender, item.recipient))
    rules = evaluate_rules(row)
    return {"action": "legacy_confirm" if rules["flagged"] else "allow", "score": rules["score"],
            "sender": {"legacy_features": row, "rules": rules, "missing_device_context": True},
            "receiver": None}


def run_episode(episode, arm, thresholds=(0, None), *, receiver_plugin=None, stress="clean",
                action_profile=DIAGNOSTIC_PROFILE):
    ensure_seed_admitted(episode.seed)
    if stress not in (*STRESSES, "stolen_key_ato"):
        raise ValueError("unregistered stress")
    bank = FastBank(episode.instruction.world_id, episode.accounts)
    attempts = []
    for background in episode.background:
        bank.create(background, "allow", bank.accounts[background.sender].owner)
        attempts.append(AttemptRecord(background.world_id, background.payment_id, background.sender,
                                      background.decision_at, background.decision_sequence))
    for raw in sorted(episode.prior_attempts, key=lambda r: (r["available_at"], r["ingestion_sequence"])):
        attempt = AttemptRecord(**raw)
        # Historical accepted attempts are real final refusals; no fabricated settled flow.
        instruction = replace(episode.instruction, payment_id=attempt.payment_id,
                              recipient=episode.background[0].recipient, amount_minor=100,
                              decision_at=attempt.available_at, decision_sequence=attempt.ingestion_sequence)
        bank.create(instruction, "final_decline", bank.accounts[instruction.sender].owner)
        attempts.append(attempt)
    incidents, coverage, context, source_events = episode_view(episode, stress)
    observation = SenderObservation(context, tuple(bank.settlements), tuple(attempts))
    public_source = {"settlements": [asdict(r) for r in observation.settlements],
                     "incidents": [asdict(r) for r in incidents], "coverage": asdict(coverage),
                     "source_events": list(source_events), "base_source_events": list(episode.source_events),
                     "feedback_records": {
                         "reports": {r.owner_report.report_id: asdict(r.owner_report) for r in incidents},
                         "case_revisions": {r.case_revision.audit_reference: asdict(r.case_revision) for r in incidents}},
                     "money_records": {
                         "ledger": {f"conditional_memory:{bank.world_id}:ledger:{i}": list(entry)
                                    for i, entry in enumerate(bank.ledger, 1)},
                         "journal": {f"conditional_memory:{bank.world_id}:journal:{pid}:{i}": list(entry)
                                     for pid, p in bank.payments.items() for i, entry in enumerate(p.journal, 1)}}}
    if arm == "legacy":
        decision = legacy_decision(episode.instruction, bank, context)
        if action_profile == LEGAL_PROFILE:
            lookup = public_decision(episode.instruction, observation, "legacy", thresholds, incidents=incidents,
                                     coverage=coverage, receiver_plugin=receiver_plugin, action_profile=action_profile)
            decision["receiver"] = lookup["receiver"]
        decision.update(apply_action_profile(decision["action"], action_profile,
                        decision["receiver"].active_incident if decision["receiver"] else None))
    else:
        decision = public_decision(episode.instruction, observation, arm, thresholds, incidents=incidents,
                                   coverage=coverage, receiver_plugin=receiver_plugin, action_profile=action_profile)
    action = decision["action"]
    item = episode.instruction
    owner = bank.accounts[item.sender].owner
    policy = {"version": "RR01-C3", "arm": arm, "thresholds": list(thresholds), "score": decision["score"],
              "action_profile": action_profile, "proposed_action": decision["proposed_action"],
              "executed_action": decision["action"], "notice_required": decision["notice_required"],
              "initial_acceptance_suspended_at": item.decision_at}
    payment = bank.create(item, action, owner, policy=policy)
    max_reserve = bank.accounts[item.sender].reserved
    response = {"attempted": False, "valid_authorization": False, "rejected": None,
                "notice_received": decision["notice_required"], "information_provided": False,
                "challenge_refreshes": 0, "repeat_requests": 0, "late_response": False}
    if action == "independent_challenge":
        options = bank.options(item.payment_id, owner, wall_at=0)
        delay = episode.private.response_delay_seconds
        if delay is not None:
            response["attempted"] = True
            possession = episode.private.possesses_key or (stress == "stolen_key_ato" and episode.private.cell.startswith("ato_"))
            payload = bank.actor_assertion(options, possesses_key=possession)
            try:
                if delay >= 120 and action_profile == LEGAL_PROFILE:
                    options = bank.options(item.payment_id, owner, wall_at=delay)
                    payload = bank.actor_assertion(options, possesses_key=possession)
                    response["challenge_refreshes"] = 1
                    response["repeat_requests"] = 1
                info = {"voluntary": True} if action_profile == LEGAL_PROFILE else None
                response["information_provided"] = action_profile == LEGAL_PROFILE
                bank.complete(item.payment_id, owner, payload, wall_at=delay, now=item.decision_at + delay,
                              response_information=info)
                response["valid_authorization"] = True
            except MoneyError as error:
                late = (str(error) == "payment_expired" and action_profile == LEGAL_PROFILE
                        and item.decision_at + delay >= payment.deadline)
                if str(error) != "independent_credential_proof_rejected" and not late:
                    raise
                response["rejected"] = str(error)
                response["late_response"] = late
    elif action == "legacy_confirm":
        response["attempted"] = True
        response["information_provided"] = action_profile == LEGAL_PROFILE
        delay = episode.private.password_response_delay_seconds
        info = {"voluntary": True} if action_profile == LEGAL_PROFILE else None
        bank.confirm(item.payment_id, owner, item.decision_at + delay, response_information=info)
        if action_profile == LEGAL_PROFILE and item.decision_at + delay >= payment.deadline:
            response["late_response"] = True
            response["rejected"] = "payment_expired"
    delay = (episode.private.password_response_delay_seconds if action == "legacy_confirm"
             else episode.private.response_delay_seconds or 0)
    horizon = max(item.decision_at + 48 * 3600, item.decision_at + delay, payment.deadline or item.decision_at)
    bank.advance(horizon)
    bank.validate()
    receipt = bank.receipt(item.payment_id)
    if receipt["reserved"] != 0 or payment.state not in ("settled", "declined", "expired", "cancelled"):
        raise MoneyError("nonterminal_after_horizon")
    ledger = [r for r in bank.ledger if r[0] == item.payment_id]
    if len(ledger) != (2 if payment.state == "settled" else 0):
        raise MoneyError("target_ledger_failure")
    return {"seed": episode.seed, "episode_id": episode.episode_id, "cell": episode.private.cell,
            "arm": arm, "stress": stress, "action_profile": action_profile,
            "thresholds": list(thresholds), "amount_minor": item.amount_minor,
            "unauthorized": episode.private.unauthorized, "key_available": episode.private.possesses_key,
            "decision": {**decision, "receiver": asdict(decision["receiver"]) if decision["receiver"] else None},
            "state": payment.state, "response": response, "challenged": action in ("independent_challenge", "legacy_confirm"),
            "independent_challenged": action == "independent_challenge", "same_session_confirmation": action == "legacy_confirm",
            "reserve_minor": max_reserve,
            "terminal_horizon": horizon, "confirmation_deadline": payment.deadline,
            "initial_acceptance_suspended_at": item.decision_at,
            "reserve_seconds": (payment.terminal_at - item.decision_at) if max_reserve else 0,
            "reserve_minor_seconds": max_reserve * (payment.terminal_at - item.decision_at) if max_reserve else 0,
            "target_ledger": ledger, "journal": payment.journal, "money": receipt,
            "historical_settled_count": len(episode.background),
            "historical_incident_loss_minor": sum(r.amount_minor for r in episode.background
                if r.payment_id in episode.private.historical_unauthorized_payment_ids),
            "public_source": public_source,
            "public_source_sha256": hashlib.sha256(canonical_json(public_source).encode()).hexdigest(),
            "binding_error": int(payment.authorization is not None and payment.authorization["binding"] != bank.binding(payment))}


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_public_sources(path):
    indexes = {}
    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            actual = hashlib.sha256(canonical_json(row["public_source"]).encode()).hexdigest()
            key = (row["episode_id"], row["stress"])
            if actual != row["sha256"] or key in indexes:
                raise MoneyError("saved_public_source_payload_mismatch_or_duplicate")
            indexes[key] = actual
    return indexes


def verify_saved_run(summary, input_path, raw_path, public_source_path, *, producer_anchor=None, arms=None, stresses=None,
                     action_profile=None):
    from scripts.phase4.rr_metrics import REGISTRATION, aggregate
    if summary.get("support", {}).get("split") == "check":
        ensure_check_outside_unit_context("cached artifact verification or decoding")
    manifest_path = Path(input_path).parent / "DATA_MANIFEST.json"
    if not manifest_path.is_file():
        raise ValueError("cached dataset admission manifest required before artifact access")
    metadata = json.loads(manifest_path.read_text(encoding="utf-8"))
    if metadata.get("split") == "check":
        ensure_check_outside_unit_context("cached input verification or decoding")
    validate_data_manifest(metadata)
    support = summary.get("support", {})
    if support.get("split") != metadata.get("split"):
        raise ValueError("cached support split mismatch")
    expected_seeds = REGISTRATION["splits"].get(support["split"] + "_seeds")
    if expected_seeds is None and (support["split"] != "control" or not metadata.get("unit_namespace")):
        raise ValueError("cached registered split or explicit control namespace required")
    anchor = summary["producer_anchor"]
    spec = summary["execution_spec"]
    if ((producer_anchor is not None and anchor != producer_anchor)
            or (arms is not None and spec["arms"] != {key: list(pair) for key, pair in arms.items()})
            or (stresses is not None and spec["stresses"] != list(stresses))
            or (action_profile is not None and spec["action_profile"] != action_profile)):
        raise ValueError("cached_run_producer_or_execution_spec_mismatch")
    anchor_sha256 = hashlib.sha256(canonical_json(anchor).encode()).hexdigest()
    if (summary["input_sha256"] != sha256(input_path) or summary["raw_sha256"] != sha256(raw_path)
            or summary["public_sources_sha256"] != sha256(public_source_path)):
        raise ValueError("cached_run_artifact_pin_mismatch")
    sources = validate_public_sources(public_source_path)
    grouped = {}
    seen = set()
    count = 0
    with Path(raw_path).open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            ensure_seed_admitted(row["seed"])
            if expected_seeds is not None and row["seed"] not in expected_seeds:
                raise ValueError("cached raw seed role mismatch")
            key = (row["arm"], row["stress"], row["episode_id"])
            if (row["producer_anchor_sha256"] != anchor_sha256 or row["arm"] not in spec["arms"]
                    or row["thresholds"] != spec["arms"][row["arm"]] or row["stress"] not in spec["stresses"]
                    or row["action_profile"] != spec["action_profile"]):
                raise ValueError("cached_raw_producer_or_thresholds_mismatch")
            if key in seen or sources.get((row["episode_id"], row["stress"])) != row["public_source_sha256"]:
                raise ValueError("cached_run_duplicate_or_source_mismatch")
            seen.add(key)
            grouped.setdefault(row["arm"] + "/" + row["stress"], []).append(row)
            count += 1
    if set(grouped) != {arm + "/" + stress for arm in spec["arms"] for stress in spec["stresses"]}:
        raise ValueError("cached raw support mismatch")
    reference_ids = None
    for rows in grouped.values():
        seeds = {row["seed"] for row in rows}
        ids = {row["episode_id"] for row in rows}
        rebuilt_support = {"status": "SUPPORTED", "split": support["split"], "seeds": len(seeds), "episodes": len(rows)}
        if (rebuilt_support != support or len(ids) != len(rows)
                or (reference_ids is not None and ids != reference_ids)
                or (expected_seeds is not None and (seeds != set(expected_seeds)
                    or any(dict(Counter(row["cell"] for row in rows if row["seed"] == seed))
                           != REGISTRATION["episodes_per_seed"] for seed in seeds)))):
            raise ValueError("cached raw support mismatch")
        reference_ids = ids
    rebuilt = {key: aggregate(rows) for key, rows in grouped.items()}
    if count != summary["rows"] or rebuilt != summary["groups"]:
        raise ValueError("cached_run_summary_differs_from_raw")
    return summary


def run_split(input_path, output_path, *, arms, stresses=STRESSES, receiver_plugin=None, joint_ready=None,
              public_source_path=None, producer_anchor=None, action_profile=DIAGNOSTIC_PROFILE):
    from scripts.phase4.rr_metrics import aggregate, verify_support
    output = Path(output_path)
    if output.exists():
        raise ValueError("preserve existing run")
    manifest = json.loads((Path(input_path).parent / "DATA_MANIFEST.json").read_text(encoding="utf-8"))
    if manifest["split"] == "check" and (not joint_ready or joint_ready.get("status") != "JOINT_READY_CHECK_AUTHORIZED"):
        raise ValueError("check execution requires root joint-ready receipt before input decode")
    if manifest["split"] == "check":
        ensure_check_outside_unit_context("execution or input decoding")
    validate_data_manifest(manifest)
    from scripts.phase4.rr_study import source_hashes, validate_joint_ready
    actual_sources = source_hashes()
    if manifest["split"] == "check":
        if producer_anchor is None or not producer_anchor.get("qualification_sha256"):
            raise ValueError("joint-ready receipt requires current qualified producer anchor")
        validate_joint_ready(joint_ready, producer_anchor["qualification_sha256"])
    if producer_anchor is None:
        producer_anchor = {"source_hashes": actual_sources, "qualification_sha256": None}
    elif producer_anchor["source_hashes"] != actual_sources:
        raise ValueError("execution producer source mismatch")
    anchor_sha256 = hashlib.sha256(canonical_json(producer_anchor).encode()).hexdigest()
    if manifest["sha256"] != sha256(input_path):
        raise ValueError("input dataset manifest mismatch")
    episodes = list(read_episodes(input_path))
    support = verify_support(episodes)
    if support["split"] != manifest["split"]:
        raise ValueError("input support differs from manifest split")
    if support["split"] == "check" and (not joint_ready or joint_ready.get("status") != "JOINT_READY_CHECK_AUTHORIZED"):
        raise ValueError("check execution requires root joint-ready receipt")
    started = time.perf_counter()
    output.parent.mkdir(parents=True, exist_ok=True)
    grouped = {}
    count = 0
    source_path = Path(public_source_path) if public_source_path else output.with_suffix(".sources.jsonl")
    if source_path.exists() and public_source_path is None:
        raise ValueError("preserve existing public source receipts")
    existing_sources = {}
    if source_path.exists():
        existing_sources = validate_public_sources(source_path)
    source_context = nullcontext(None) if existing_sources else source_path.open("w", encoding="utf-8", newline="\n")
    with output.open("w", encoding="utf-8", newline="\n") as stream, source_context as sources:
        for arm_name, thresholds in arms.items():
            for stress in stresses:
                traces = []
                for episode in episodes:
                    trace = run_episode(episode, arm_name, thresholds, receiver_plugin=receiver_plugin, stress=stress,
                                        action_profile=action_profile)
                    trace["producer_anchor_sha256"] = anchor_sha256
                    public_source = trace.pop("public_source")
                    if existing_sources:
                        if existing_sources.get((trace["episode_id"], stress)) != trace["public_source_sha256"]:
                            raise MoneyError("common_public_source_mismatch")
                    elif arm_name == next(iter(arms)):
                        sources.write(canonical_json({"episode_id": trace["episode_id"], "stress": stress,
                                                      "sha256": trace["public_source_sha256"], "public_source": public_source}) + "\n")
                    stream.write(canonical_json(trace) + "\n")
                    traces.append(trace)
                    count += 1
                grouped[arm_name + "/" + stress] = aggregate(traces)
    import psutil
    memory = psutil.Process().memory_info()
    return {"rows": count, "elapsed_seconds": time.perf_counter() - started,
            "producer_anchor": producer_anchor,
            "execution_spec": {"arms": {key: list(pair) for key, pair in arms.items()}, "stresses": list(stresses),
                               "action_profile": action_profile},
            "process_peak_working_set_bytes": memory.peak_wset, "process_peak_private_commit_bytes": memory.peak_pagefile,
            "input_sha256": sha256(input_path), "raw_sha256": sha256(output), "public_sources_sha256": sha256(source_path),
            "support": support, "groups": grouped}


if __name__ == "__main__":
    # The workflow CLI is in rr_study; this module remains importable by RR-B.
    from scripts.phase4.rr_study import main
    main()
