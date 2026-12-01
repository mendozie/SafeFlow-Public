"""Durable replay; private labels are joined only after saved detector outputs."""

import copy
import hashlib
import importlib.metadata
import json
import platform
from datetime import timedelta
from pathlib import Path
from uuid import uuid5

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from bank.detector import evaluate
from bank.models import Account, ReplayResult, ReplayRun, ReplayTruth, World
from bank.release_policy import require_private_compute, require_run_write, require_world_write
from safeflow.contracts import ObservedEvent
from safeflow.evaluation import classification_metrics
from safeflow.rules import RuleConfig, evaluate_rules


def initialize_banking(run, dataset):
    require_run_write(run)
    require_private_compute()
    world = World.objects.create(
        id=run.pk,
        name=f"Поток {str(run.pk)[:8]}",
        clock=dataset.events[0].occurred_at,
        artifact_id=run.config["artifact_id"],
        detector_mode="hybrid" if run.config["artifact_id"] else "rules",
    )
    owners = {}
    for index, client in enumerate(dataset.world["clients"]):
        if index == 0:
            owner = run.owner
        else:
            owner = get_user_model().objects.create_user(username=f"sim-{run.pk.hex}-{index}", password=None)
        owners[client["client_id"]] = owner
    for index, account in enumerate(dataset.world["accounts"]):
        Account.objects.create(
            id=uuid5(run.pk, account["account_id"]),
            world=world,
            owner=owners[account["client_id"]],
            name=f"Участник {index // 2 + 1} · Счёт {index % 2 + 1}",
            balance=account["initial_balance_minor"],
        )
    for event in run.events:
        event.update(
            stream_id=str(world.pk),
            event_id=str(uuid5(run.pk, event["event_id"])),
            source_account_id=str(uuid5(run.pk, event["source_account_id"])),
            target_account_id=str(uuid5(run.pk, event["target_account_id"])),
        )
    run.world = world


def replay_step(run_id, schedule=True, generation=None, position=None):
    require_private_compute()
    # Commit the observed worker start before costly generation. A generation
    # failure rolls back its money/results, not the fact that work began.
    with transaction.atomic():
        run = ReplayRun.objects.select_for_update().get(pk=run_id)
        require_run_write(run)
        if (generation is not None and generation != run.generation) or (
            position is not None and position != run.position
        ):
            return
        if run.state not in ("queued", "running"):
            return
        if run.started_at is None and run.created_at is not None:
            run.started_at = timezone.now()
        run.state = "running"
        run.updated_at = timezone.now()
        run.save(update_fields=["started_at", "state", "updated_at"])
    if run.config.get("batch_generation"):
        from bank.lab_generation import prepare_generation, publish_generation

        expected_config = copy.deepcopy(run.config)
        expected_generation = run.generation
        prepared = prepare_generation(expected_config)
        with transaction.atomic():
            current = ReplayRun.objects.select_for_update().get(pk=run_id)
            if (
                current.state != "running"
                or current.generation != expected_generation
                or current.position != 0
                or current.config != expected_config
                or current.events
            ):
                return
            publish_generation(current, prepared)
    else:
        _replay_step(run_id, schedule, generation, position)


@transaction.atomic
def _replay_step(run_id, schedule=True, generation=None, position=None):
    require_private_compute()
    run = ReplayRun.objects.select_for_update().get(pk=run_id)
    require_run_write(run)
    if (generation is not None and generation != run.generation) or (position is not None and position != run.position):
        return
    if run.state in ("paused", "cancelled", "failed", "succeeded"):
        return
    if not run.events:
        from safeflow.generator import GeneratorConfig, generate

        config = GeneratorConfig(
            **{key: run.config[key] for key in ("n", "seed", "fraud_ratio", "duration_days", "clients")}
        )
        dataset = generate(config, fraud_scenario=run.config.get("fraud_scenario", "mixed"))
        run.events = [event.model_dump(mode="json") for event in dataset.events]
        if run.config["mode"] == "banking":
            initialize_banking(run, dataset)
        truth = [
            row.model_dump(mode="json") | {"event_id": event["event_id"]}
            for row, event in zip(dataset.truth, run.events, strict=True)
        ]
        ReplayTruth.objects.create(run=run, rows=truth)
        raw = json.dumps(run.events, sort_keys=True).encode()
        run.manifest = {
            "generator": "generator.v2",
            "purpose": run.config.get("purpose", "educational"),
            "fraud_scenario": run.config.get("fraud_scenario", "mixed"),
            "config": config.model_dump(mode="json"),
            "events_sha256": hashlib.sha256(raw).hexdigest(),
            "world": dataset.world,
            "quality_status": "diagnostic_only",
            "training": "not_performed",
            "python": platform.python_version(),
            "packages": {
                name: importlib.metadata.version(name) for name in ("Django", "scikit-learn", "numpy", "procrastinate")
            },
            "source_hashes": {
                name: hashlib.sha256((Path(__file__).resolve().parents[1] / name).read_bytes()).hexdigest()
                for name in (
                    "safeflow/generator.py",
                    "safeflow/features.py",
                    "safeflow/contracts.py",
                    "bank/replay_service.py",
                    "bank/services.py",
                    "bank/detector.py",
                )
            },
            "bank_id_mapping": "uuid5(run_id, original_id)" if run.config["mode"] == "banking" else None,
        }
        run.state = "running"
        run.save()
    position = run.position
    event = ObservedEvent.model_validate(run.events[position])
    payment = None
    if run.config["mode"] == "banking":
        from bank.services import create_transfer, process_due

        world = World.objects.select_for_update().get(pk=run.world_id)
        require_world_write(world)
        world.clock = event.occurred_at
        world.save(update_fields=["clock"])
        process_due(world.pk)
        source = Account.objects.select_related("owner").get(pk=event.source_account_id)
        payment, _ = create_transfer(
            source.owner,
            {
                "source": str(event.source_account_id),
                "target": str(event.target_account_id),
                "amount_minor": event.money.amount_minor,
                "idempotency_key": f"{run.pk}:{event.event_seq}",
                "note": "Синтетический поток",
            },
            public_event=event,
        )
        result = payment.assessment
    else:
        result = evaluate(
            [ObservedEvent.model_validate(row) for row in run.events[: position + 1]], run.config["artifact_id"]
        )
        rules_config = RuleConfig()
        result["rules"] = evaluate_rules(result["features"], rules_config)
        result["rules_config"] = rules_config.model_dump(mode="json")
    if run.config["artifact_id"] and result["model_status"] != "ready":
        raise ValueError("selected_model_unavailable")
    ReplayResult.objects.create(run=run, position=position, event_id=event.event_id, assessment=result, payment=payment)
    run.position += 1
    if run.position == run.total:
        results = list(run.replayresult_set.order_by("position"))
        labels = [row["is_fraud"] for row in run.replaytruth.rows]
        run.metrics = {"rules": classification_metrics(labels, [r.assessment["rules"] for r in results])}
        if all(r.assessment["model_score"] is not None for r in results):
            run.metrics["ml"] = classification_metrics(
                labels,
                [{"score": r.assessment["model_score"], "flagged": r.assessment["model_flagged"]} for r in results],
            )
            run.metrics["hybrid"] = classification_metrics(
                labels,
                [
                    {
                        "score": max(r.assessment["model_score"], float(r.assessment["rules"]["flagged"])),
                        "flagged": r.assessment["model_flagged"] or r.assessment["rules"]["flagged"],
                    }
                    for r in results
                ],
            )
        run.state = "succeeded"
    run.updated_at = timezone.now()
    if run.state == "succeeded":
        run.finished_at = run.updated_at
    run.save()
    if schedule and run.state == "running":
        from bank.tasks import replay_task

        replay_task.configure(schedule_at=timezone.now() + timedelta(seconds=1 / run.config["pace_per_second"])).defer(
            run_id=str(run.pk), generation=run.generation, position=run.position
        )
