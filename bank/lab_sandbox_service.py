"""Persist laboratory intent and publish fenced worker results."""

import hashlib
import json
import math
import time
from uuid import uuid4

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers

from bank.lab_analysis import _is_final_data, sandbox_data, saved_rows, snapshot_hash
from bank.models import LabSandboxRun, ReplayRun
from bank.release_policy import require_sandbox_work
from bank.services import Conflict
from safeflow.rules import RuleConfig


def validate_config(config):
    basis = config.get("basis")
    rules = config.get("rules")
    threshold = config.get("threshold")
    signals = config.get("hidden_signals", [])
    if basis not in ("rules", "ml", "hybrid"):
        raise serializers.ValidationError("invalid_basis")
    if (
        not isinstance(signals, list)
        or any(type(signal) is not str or signal not in ("recipient_new", "device_changed") for signal in signals)
        or len(signals) != len(set(signals))
    ):
        raise serializers.ValidationError("invalid_hidden_signals")
    if signals and basis != "rules":
        raise serializers.ValidationError("changed_observations_require_new_model_scores")
    if rules is not None:
        if not isinstance(rules, dict) or basis == "ml":
            raise serializers.ValidationError("invalid_rules")
        try:
            RuleConfig(**rules)
        except (TypeError, ValueError) as exc:
            raise serializers.ValidationError("invalid_rules") from exc
    if threshold is not None and (
        type(threshold) not in (int, float) or not math.isfinite(threshold) or not 0 <= threshold <= 1
    ):
        raise serializers.ValidationError("invalid_threshold")
    if (basis == "rules" and threshold is not None) or (basis in ("ml", "hybrid") and threshold is None):
        raise serializers.ValidationError("invalid_threshold_for_basis")
    return config


def checked_source(run):
    rows = saved_rows(run)
    if _is_final_data(run.config) or _is_final_data(run.manifest):
        raise serializers.ValidationError("final_test_tuning_forbidden")
    digest_input = {
        "rows_sha256": snapshot_hash(rows),
        "source_config": run.config,
        "source_manifest": run.manifest,
    }
    source_hash = hashlib.sha256(json.dumps(digest_input, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return rows, source_hash


def submit(run, key, config, *, rows=None, source_hash=None, input_version="lab.sandbox.v1", retry_of=None):
    """Caller holds the source lock and an atomic transaction."""
    require_sandbox_work(run, config, len(rows) if rows is not None else None)
    validate_config(config)
    if rows is None or source_hash is None:
        rows, source_hash = checked_source(run)
    existing = LabSandboxRun.objects.filter(source=run, idempotency_key=key).first()
    if existing:
        if (
            existing.config != config
            or existing.source_sha256 != source_hash
            or existing.input_version != input_version
            or existing.retry_of_id != (retry_of.pk if retry_of else None)
        ):
            raise Conflict("sandbox_idempotency_conflict")
        return existing, False
    record = LabSandboxRun.objects.create(
        source=run,
        idempotency_key=key,
        input_version=input_version,
        source_sha256=source_hash,
        config=config,
        retry_of=retry_of,
    )
    from bank.tasks import sandbox_task

    sandbox_task.defer(sandbox_id=str(record.pk))
    return record, True


def execute_sandbox(sandbox_id):
    """Safe for at-least-once delivery, cancellation and worker recovery."""
    with transaction.atomic():
        record = LabSandboxRun.objects.select_for_update().get(pk=sandbox_id)
        require_sandbox_work(record.source, record.config)
        if record.state not in ("queued", "running"):
            return
        token = uuid4()
        record.state = "running"
        record.execution_token = token
        fields = ["state", "execution_token"]
        if record.started_at is None:
            record.started_at = timezone.now()
            fields.append("started_at")
        record.save(update_fields=fields)

    started = time.perf_counter()
    result = None
    error = ""
    rows_evaluated = 0
    try:
        run = ReplayRun.objects.get(pk=record.source_id)
        rows, current_hash = checked_source(run)
        require_sandbox_work(run, record.config, len(rows))
        if current_hash != record.source_sha256:
            raise ValueError("sandbox_source_changed")
        config = record.config
        result = sandbox_data(
            run, rows, config["basis"], config["rules"], config["threshold"], config.get("hidden_signals", [])
        )
        rows_evaluated = len(rows)
    except serializers.ValidationError as exc:
        error = str(exc.detail[0] if isinstance(exc.detail, list) else exc.detail)[:200]
    except (ValueError, TypeError, KeyError, Conflict) as exc:
        error = str(exc)[:200]
    except Exception as exc:
        error = f"{type(exc).__name__}: sandbox_worker_error"

    with transaction.atomic():
        record = LabSandboxRun.objects.select_for_update().get(pk=sandbox_id)
        if record.state != "running" or record.execution_token != token:
            return
        if not error:
            try:
                current = ReplayRun.objects.select_for_update().get(pk=record.source_id)
                _, current_hash = checked_source(current)
                if current_hash != record.source_sha256 or record.config != config:
                    error = "sandbox_source_or_config_changed"
                else:
                    require_sandbox_work(current, record.config)
            except (Conflict, serializers.ValidationError) as exc:
                error = str(exc)[:200]
        record.state = "failed" if error else "succeeded"
        record.error = error
        record.result = {} if error else result
        record.finished_at = timezone.now()
        record.resource_usage = {
            "elapsed_ms": max(0, round((time.perf_counter() - started) * 1000)),
            "rows_evaluated": rows_evaluated,
        }
        record.execution_token = None
        record.save(update_fields=["state", "error", "result", "finished_at", "resource_usage", "execution_token"])
