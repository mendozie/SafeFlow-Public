"""Public funded ledgers and label-blind source operators for receiver study v1."""

import hashlib
import json
import math
import random
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from scripts.phase4.event_v2_run import digest, save_json
from scripts.phase4.receiver_observation_v1 import (
    FEATURE_NAMES,
    WINDOWS,
    ObservationCutoff,
    ReceiverSourceSnapshot,
    SettledTransferObservation,
    project_receiver_observations,
)


def _time(value):
    if type(value) is not str:
        raise ValueError("native_timestamp_string_required")
    result = datetime.fromisoformat(value)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("aware_timestamp_required")
    return result.astimezone(timezone.utc)


def _integer(value, *, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError("native_nonnegative_integer_required")
    return value


def _rate(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("native_probability_required")
    return value


def _id(value):
    if type(value) is not str or not value.strip():
        raise ValueError("native_identifier_required")
    return value


def _hash(value):
    def serialize(item):
        if type(item) is datetime:
            return item.isoformat()
        raise TypeError("unsupported_public_hash_value")

    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, default=serialize).encode("utf-8")
    ).hexdigest()


def make_component(root, family_index, component_index, config):
    """Construct public transfers before any private counterfactual annotation."""
    for value in (root, family_index, component_index):
        _integer(value)
    token = f"receiver-world-v1|{root}|{family_index}|{component_index}"
    rng = random.Random(int(hashlib.sha256(token.encode()).hexdigest(), 16))
    masks = random.Random(int(hashlib.sha256((token + "|source-masks").encode()).hexdigest(), 16))
    component_id = "C" + hashlib.sha256(token.encode()).hexdigest()[:20]

    def identifier(kind, number):
        return kind + hashlib.sha256(f"{token}|{kind}|{number}".encode()).hexdigest()[:20]

    profile = config["profiles"][family_index]
    base = _time(config["base_at"])
    n_peers = max(1, _integer(profile["counterparties"]))
    owner, receiver = identifier("A", 0), identifier("A", 1)
    peers = [identifier("A", i + 2) for i in range(n_peers)]
    supplier = identifier("A", n_peers + 2)
    opening = _integer(config["opening_sender_minor"], minimum=1)
    accounts = [dict(account_id=owner, owner_id=identifier("P", 0), bank_id="b0", opening_minor=opening)]
    for i, account in enumerate([receiver, *peers, supplier], 1):
        accounts.append(
            dict(
                account_id=account,
                owner_id=identifier("P", i),
                bank_id="b0" if rng.random() < 0.5 else "b1",
                opening_minor=opening if account in peers else 0,
            )
        )
    transfers = []

    def transfer(sender, recipient, amount, at, instruction=None):
        number = len(transfers)
        transfers.append(
            dict(
                event_id=identifier("E", number),
                instruction_id=instruction or identifier("I", number),
                sender_account_id=sender,
                receiver_account_id=recipient,
                amount_minor=_integer(amount, minimum=1),
                occurred_at=at.isoformat(),
                neutral_order=number,
                loss_uniform=masks.random(),
                unknown_uniform=masks.random(),
                unknown_endpoint="sender" if masks.random() < 0.5 else "receiver",
            )
        )

    low = _integer(config["amount_minor_min"], minimum=1)
    high = _integer(config["amount_minor_max"], minimum=low)
    jitter = _integer(config["cadence_jitter_seconds"])
    for i, offset in enumerate(profile["receipt_offsets_seconds"]):
        if type(offset) is not int or offset >= 0:
            raise ValueError("past_receipt_offsets_required")
        transfer(
            peers[i % n_peers],
            receiver,
            rng.randint(low, high),
            base + timedelta(seconds=offset + rng.randint(-jitter, jitter)),
        )
    fraction = _integer(profile["onward_fraction_per_mille"])
    if fraction > 1000:
        raise ValueError("onward_fraction_exceeds_receipts")
    total = sum(row["amount_minor"] for row in transfers)
    onward = total * fraction // 1000
    if onward:
        transfer(receiver, supplier, onward, base + timedelta(seconds=profile["onward_offset_seconds"]))
    probes = []
    for i in range(_integer(config["probes_per_component"], minimum=1)):
        at = base + timedelta(seconds=i * _integer(config["probe_step_seconds"], minimum=1))
        instruction = identifier("Q", i)
        amount = rng.randint(low, high)
        probes.append(
            dict(
                instruction_id=instruction,
                at=at.isoformat(),
                neutral_order=len(profile["receipt_offsets_seconds"]) + 1000 + i,
                amount_minor=amount,
            )
        )
        transfer(
            owner,
            receiver,
            amount,
            at + timedelta(seconds=_integer(config["settlement_delay_seconds"], minimum=1)),
            instruction,
        )
    if len(transfers) > _integer(config["settlement_cap"], minimum=1):
        raise ValueError("settlement_cap_exceeded")
    component = dict(
        component_id=component_id,
        family_index=family_index,
        owner_account_id=owner,
        receiver_account_id=receiver,
        observing_bank_id="b0",
        account_registry=accounts,
        transfers=transfers,
        probes=probes,
        coverage_from=(base - timedelta(days=_integer(config["history_days"], minimum=1))).isoformat(),
        coverage_uniform=masks.random(),
    )
    validate_ledger(component)
    return component


def validate_ledger(component):
    """Verify funding against independent chronological balances, not flow totals."""
    balances = {}
    for account in component["account_registry"]:
        key = _id(account["account_id"])
        if key in balances:
            raise ValueError("duplicate_account")
        balances[key] = _integer(account["opening_minor"])
        _id(account["owner_id"])
        _id(account["bank_id"])
    initial = sum(balances.values())
    seen_events, seen_instructions = set(), set()
    order_keys = [(_time(row["occurred_at"]), _integer(row["neutral_order"])) for row in component["transfers"]]
    if len(set(order_keys)) != len(order_keys):
        raise ValueError("ambiguous_settlement_order")
    ordered = sorted(
        component["transfers"], key=lambda row: (_time(row["occurred_at"]), _integer(row["neutral_order"]))
    )
    for row in ordered:
        event, instruction = _id(row["event_id"]), _id(row["instruction_id"])
        if event in seen_events or instruction in seen_instructions:
            raise ValueError("duplicate_settlement")
        seen_events.add(event)
        seen_instructions.add(instruction)
        sender, receiver = _id(row["sender_account_id"]), _id(row["receiver_account_id"])
        if sender not in balances or receiver not in balances or sender == receiver:
            raise ValueError("unknown_or_self_settlement_account")
        amount = _integer(row["amount_minor"], minimum=1)
        if balances[sender] < amount:
            raise ValueError("insufficient_settlement_balance")
        balances[sender] -= amount
        balances[receiver] += amount
        if sum(balances.values()) != initial:
            raise ValueError("money_not_conserved")
    return dict(
        settlements=len(ordered),
        initial_total_minor=initial,
        final_total_minor=sum(balances.values()),
        minimum_final_balance_minor=min(balances.values()),
        final_balances=balances,
    )


def source_view(component, regime, position):
    """Apply public source scope before missingness; never repair masked endpoints."""
    validate_ledger(component)  # Native primitives and funding precede scope joins.
    _integer(position)
    probe_ids = []
    for item in component["probes"]:
        probe_ids.append(_id(item["instruction_id"]))
        _time(item["at"])
        _integer(item["neutral_order"])
        _integer(item["amount_minor"], minimum=1)
    if len(set(probe_ids)) != len(probe_ids):
        raise ValueError("duplicate_probe_instruction")
    probe = component["probes"][position]
    _id(probe["instruction_id"])
    _integer(probe["neutral_order"])
    _integer(probe["amount_minor"], minimum=1)
    at = _time(probe["at"])
    scope = _id(regime["scope"])
    if scope not in ("none", "local", "bank", "shared", "late"):
        raise ValueError("unknown_source_scope")
    lag = _integer(regime["lag_seconds"])
    stale = _integer(regime["stale_seconds"])
    loss, unknown, coverage = (_rate(regime[key]) for key in ("loss", "unknown", "coverage"))
    if scope == "shared" and _rate(component["coverage_uniform"]) >= coverage:
        scope = "local"
        lag, stale, loss, unknown = 0, 0, 0, 0
    receiver, owner = _id(component["receiver_account_id"]), _id(component["owner_account_id"])
    bank = _id(component["observing_bank_id"])
    banks = {_id(a["account_id"]): _id(a["bank_id"]) for a in component["account_registry"]}
    receiver_bank = banks[receiver]
    own_receiver = receiver_bank == bank
    source_started = _time(component["coverage_from"])
    coverage_from = max(source_started, at - timedelta(days=_integer(regime["history_days"], minimum=1)))
    selected = []
    for row in component["transfers"]:
        if scope in ("none", "late"):
            continue
        if _time(row["occurred_at"]) < source_started:
            continue
        sender, recipient = row["sender_account_id"], row["receiver_account_id"]
        visible = (
            scope == "shared"
            or (scope == "bank" and own_receiver and (sender == receiver or recipient == receiver))
            or (scope == "local" and sender == owner and recipient == receiver)
            or (scope == "bank" and not own_receiver and banks[sender] == bank and recipient == receiver)
        )
        if not visible or _rate(row["loss_uniform"]) < loss:
            continue
        if _rate(row["unknown_uniform"]) < unknown:
            endpoint = _id(row["unknown_endpoint"])
            if endpoint == "sender":
                sender = None
            elif endpoint == "receiver":
                recipient = None
            else:
                raise ValueError("unknown_endpoint_selector")
        selected.append((row, sender, recipient, _time(row["occurred_at"]) + timedelta(seconds=lag)))
    # Merge public first arrivals with public assessment tokens. Future arrivals
    # cannot change an earlier sequence; list order and private annotations cannot.
    timeline = [(arrival, _integer(row["neutral_order"]), "event", row["event_id"]) for row, _, _, arrival in selected]
    timeline += [
        (_time(p["at"]), _integer(p["neutral_order"]), "probe", p["instruction_id"]) for p in component["probes"]
    ]
    timeline.sort()
    sequences = {(kind, identifier): i for i, (_at, _order, kind, identifier) in enumerate(timeline)}
    # Retention drops payloads, not immutable receipt identifiers or sequence
    # numbers. Expired receipts still occupied their original arrival positions.
    selected = [item for item in selected if _time(item[0]["occurred_at"]) >= coverage_from]
    cutoff = ObservationCutoff(at, sequences[("probe", probe["instruction_id"])])
    metadata = dict(
        scope=scope,
        selected_records=len(selected),
        lag_seconds=lag,
        loss=loss,
        unknown=unknown,
        coverage=coverage,
        stale_seconds=stale,
    )
    if scope in ("none", "late"):
        return [], None, cutoff, metadata
    as_of = cutoff if not stale else ObservationCutoff(at - timedelta(seconds=stale), 0)
    full_scope = scope == "shared" or (scope == "bank" and own_receiver)
    complete = full_scope and not (lag or loss or unknown)
    visibility = (
        "established_feed" if scope == "shared" else "bank_account" if scope == "bank" and own_receiver else "none"
    )
    source_id = "source-" + _id(regime["name"])
    snapshot = ReceiverSourceSnapshot(
        source_id,
        bank,
        receiver,
        as_of,
        coverage_from,
        bool(complete),
        visibility,
        bool(complete and visibility != "none"),
        receiver_bank,
    )
    records = [
        SettledTransferObservation(
            row["event_id"],
            row["instruction_id"],
            sender,
            recipient,
            row["amount_minor"],
            _time(row["occurred_at"]),
            arrival,
            sequences[("event", row["event_id"])],
            source_id,
            bank,
        )
        for row, sender, recipient, arrival in selected
    ]
    return records, snapshot, cutoff, metadata


def project_component(component, regime, position):
    records, source, cutoff, _metadata = source_view(component, regime, position)
    return project_receiver_observations(
        records,
        receiver_account_id=component["receiver_account_id"],
        candidate_instruction_id=component["probes"][position]["instruction_id"],
        cutoff=cutoff,
        source=source,
    )


def public_prefix(component, regime, position):
    records, source, cutoff, _metadata = source_view(component, regime, position)
    return _public_prefix(component, position, records, source, cutoff)


def _public_prefix(component, position, records, source, cutoff):
    visible = (
        []
        if source is None
        else [
            asdict(row)
            for row in records
            if (row.observed_at, row.ingestion_sequence) < (cutoff.at, cutoff.ingestion_sequence)
            and (row.observed_at, row.ingestion_sequence) < (source.as_of.at, source.as_of.ingestion_sequence)
            and row.instruction_id != component["probes"][position]["instruction_id"]
        ]
    )
    visible.sort(key=lambda row: (row["observed_at"], row["ingestion_sequence"], row["event_id"]))
    registry = [
        {key: row[key] for key in ("account_id", "owner_id", "bank_id", "opening_minor")}
        for row in component["account_registry"]
    ]
    registry.sort(key=lambda row: row["account_id"])
    original = component["probes"][position]
    candidate = {key: original[key] for key in ("instruction_id", "neutral_order", "amount_minor")}
    candidate["at"] = _time(original["at"]).isoformat()
    return dict(
        registry=registry,
        candidate=candidate,
        cutoff=asdict(cutoff),
        source=None if source is None else asdict(source),
        records=visible,
    )


def availability_counts(component, position, records, source, cutoff, metadata):
    """Paired missed-record causes, conditional on scope, masks and retention.

    First arrival after assessment and a stale snapshot are disjoint. Unknown
    endpoints are not repaired; the late-source placebo separately counts
    eligible canonical records that an uninstalled feed could not deliver.
    """
    receiver = component["receiver_account_id"]
    probe = component["probes"][position]
    current = probe["instruction_id"]
    candidate_key = (cutoff.at, probe["neutral_order"])
    neutral_orders = {row["event_id"]: row["neutral_order"] for row in component["transfers"]}
    result = {}
    for window, delta in WINDOWS:
        result[window] = {}
        for direction, endpoint in (("incoming", "receiver_account_id"), ("outgoing", "sender_account_id")):
            counts = dict(late_arrival_count=0, stale_snapshot_count=0, late_source_count=0)
            for row in records:
                if (
                    getattr(row, endpoint) != receiver
                    or row.instruction_id == current
                    or row.occurred_at < cutoff.at - delta
                    or (row.occurred_at, neutral_orders[row.event_id]) >= candidate_key
                ):
                    continue
                arrival = (row.observed_at, row.ingestion_sequence)
                if arrival >= (cutoff.at, cutoff.ingestion_sequence):
                    counts["late_arrival_count"] += 1
                elif source is not None and arrival >= (source.as_of.at, source.as_of.ingestion_sequence):
                    counts["stale_snapshot_count"] += 1
            if metadata["scope"] == "late":
                counts["late_source_count"] = sum(
                    row[endpoint] == receiver
                    and row["instruction_id"] != current
                    and max(_time(component["coverage_from"]), cutoff.at - delta) <= _time(row["occurred_at"])
                    and (_time(row["occurred_at"]), row["neutral_order"]) < candidate_key
                    for row in component["transfers"]
                )
            result[window][direction] = counts
    return result


def development_checks(protocol):
    """Literal gate independent of study seeds and of private label generation."""
    at = datetime(2026, 11, 1, 12, tzinfo=timezone.utc)
    cutoff = ObservationCutoff(at, 2)
    source = ReceiverSourceSnapshot("s", "b", "r", cutoff, at - timedelta(days=31), True, "established_feed", True)
    records = [
        SettledTransferObservation(
            "e", "past", "p", "r", 100, at - timedelta(minutes=10), at - timedelta(minutes=5), 1, "s", "b"
        )
    ]

    def project(rows):
        return project_receiver_observations(
            rows, receiver_account_id="r", candidate_instruction_id="current", cutoff=cutoff, source=source
        )

    expected = project(records)
    if expected["incoming_total_minor_1h"] != 100 or expected["incoming_total_distinct_counterparties_1h"] != 1:
        raise ValueError("literal_cross_owner_projection_failed")
    late = SettledTransferObservation(
        "late", "future", "q", "r", 200, at - timedelta(minutes=2), at + timedelta(seconds=1), 3, "s", "b"
    )
    if project(records + [late]) != expected or project(records * 2) != expected:
        raise ValueError("causal_or_duplicate_projection_failed")
    wrong = SettledTransferObservation("late", "future", "q", "r", 200, late.occurred_at, late.occurred_at, 1, "s", "b")
    if project(records + [wrong])["incoming_total_minor_1h"] != 300:
        raise ValueError("wrong_availability_positive_control_not_detected")
    current = SettledTransferObservation(
        "current-event", "current", "q", "r", 200, at - timedelta(seconds=2), at - timedelta(seconds=1), 1, "s", "b"
    )
    if project(records + [current]) != expected:
        raise ValueError("current_instruction_leak")
    empty = project([])
    unknown = project_receiver_observations(
        [], receiver_account_id="r", candidate_instruction_id="current", cutoff=cutoff, source=None
    )
    if empty["incoming_total_count_30d"] != 0 or unknown["incoming_total_count_30d"] is not None:
        raise ValueError("unknown_or_zero_gate_failed")
    ledger = dict(
        account_registry=[
            dict(account_id="p", owner_id="person-p", bank_id="b", opening_minor=100),
            dict(account_id="r", owner_id="person-r", bank_id="b", opening_minor=0),
            dict(account_id="s", owner_id="person-s", bank_id="b", opening_minor=0),
        ],
        transfers=[
            dict(
                event_id="funded-in",
                instruction_id="funded-i",
                sender_account_id="p",
                receiver_account_id="r",
                amount_minor=100,
                occurred_at=(at - timedelta(minutes=10)).isoformat(),
                neutral_order=0,
            ),
            dict(
                event_id="funded-out",
                instruction_id="funded-o",
                sender_account_id="r",
                receiver_account_id="s",
                amount_minor=90,
                occurred_at=(at - timedelta(minutes=5)).isoformat(),
                neutral_order=1,
            ),
        ],
    )
    funded = validate_ledger(ledger)
    if funded["final_total_minor"] != 100 or funded["final_balances"]["r"] != 10:
        raise ValueError("literal_funding_witness_failed")
    ledger["transfers"][1]["amount_minor"] = 101
    try:
        validate_ledger(ledger)
    except ValueError as exc:
        if str(exc) != "insufficient_settlement_balance":
            raise
    else:
        raise ValueError("unfunded_positive_control_not_detected")
    return dict(
        status="passed",
        literal_cross_owner_minor=100,
        wrong_availability_minor=300,
        future_current_duplicate_gates=True,
        unknown_zero_gate=True,
        literal_funding_minor=100,
        insufficient_funding_detected=True,
        fit_attempts=0,
        study_rows=0,
        protocol_world_roots_count=len(protocol["world"]["roots"]),
    )


def source_stage(output, protocol):
    target = Path(output) / "sources"
    target.mkdir(exist_ok=True)
    config, regimes = protocol["world"], protocol["regimes"]
    worlds = [
        [
            make_component(root, family, k, config)
            for family in range(len(config["families"]))
            for k in range(config["components_per_family"])
        ]
        for root in config["roots"]
    ]
    components = len(worlds[0])
    shape = (len(worlds), len(regimes), components, config["probes_per_component"])
    features = np.full(shape + (len(FEATURE_NAMES),), -1, dtype=np.int64)
    hashes = np.empty(shape, dtype="U64")
    availability = []
    for r, world in enumerate(worlds):
        for m, regime in enumerate(regimes):
            measurements = {
                label: {
                    window: {
                        direction: dict(late_arrival_count=0, stale_snapshot_count=0, late_source_count=0)
                        for direction in ("incoming", "outgoing")
                    }
                    for window, _ in WINDOWS
                }
                for label in ("first", "all")
            }
            for k, component in enumerate(world):
                for position in range(shape[-1]):
                    records, snapshot, cutoff, metadata = source_view(component, regime, position)
                    values = project_receiver_observations(
                        records,
                        receiver_account_id=component["receiver_account_id"],
                        candidate_instruction_id=component["probes"][position]["instruction_id"],
                        cutoff=cutoff,
                        source=snapshot,
                    )
                    features[r, m, k, position] = [-1 if values[key] is None else values[key] for key in FEATURE_NAMES]
                    hashes[r, m, k, position] = _hash(_public_prefix(component, position, records, snapshot, cutoff))
                    causes = availability_counts(component, position, records, snapshot, cutoff, metadata)
                    for label in ("first", "all") if position == 0 else ("all",):
                        for window, directions in causes.items():
                            for direction, counts in directions.items():
                                for name, count in counts.items():
                                    measurements[label][window][direction][name] += count
            availability.append(dict(root=config["roots"][r], regime=regime["name"], **measurements))
    save_json(
        target / "availability_counts.json",
        dict(
            schema="receiver-first-availability-counts.v1",
            groups=availability,
            unit="record-assessment pairs, conditional on retained public source scope and unknown endpoint masks",
            counts_overlap_omitted=True,
            late_arrival_and_stale_are_disjoint=True,
        ),
    )
    save_json(
        target / "public-worlds.json",
        dict(
            schema="receiver-public-ledger.v1",
            worlds=worlds,
            funding_model="hypothetical opening balances, no credit provenance",
            labels_in_ledger=False,
        ),
    )
    np.savez_compressed(target / "features.npz", features=features)
    np.savez_compressed(target / "prefix_hashes.npz", hashes=hashes)
    index = dict(
        schema="receiver-source-index.v1",
        feature_names=list(FEATURE_NAMES),
        roots=config["roots"],
        regime_names=[row["name"] for row in regimes],
        components=[
            [
                {
                    key: component[key]
                    for key in ("component_id", "family_index", "owner_account_id", "receiver_account_id")
                }
                for component in world
            ]
            for world in worlds
        ],
        shape=list(features.shape),
    )
    save_json(target / "source_index.json", index)
    # Outcomes reference already-saved public prefixes. They are not copies of
    # rows, independent samples, observed fraud frequencies or projector input.
    save_json(
        target / "prefix_witnesses.json",
        dict(
            schema="receiver-counterfactual-reference.v1",
            outcomes=["lawful", "APP", "ATO"],
            representation="same prefix hash reference for each outcome",
            prefix_hashes_sha256=digest(target / "prefix_hashes.npz"),
            features_sha256=digest(target / "features.npz"),
            independent_components=len(worlds) * components,
            canonical_probes=len(worlds) * components * shape[-1],
            projected_prefixes=int(np.prod(shape)),
            label_weights_estimated=False,
        ),
    )
    summary = dict(
        status="passed",
        fit_attempts=0,
        matrix_shape=list(features.shape),
        canonical_probes=len(worlds) * components * shape[-1],
        projected_prefixes=int(np.prod(shape)),
        canonical_settlements=sum(len(c["transfers"]) for w in worlds for c in w),
        funding_checks=[validate_ledger(c) | {"component_id": c["component_id"]} for w in worlds for c in w],
        source_operators=regimes,
        counterfactual_samples_not_tripled=True,
    )
    save_json(target / "summary.json", summary)
    return summary
