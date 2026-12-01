import base64
import binascii
import csv
import io
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import F, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import path
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from bank.lab_analysis import (
    filter_rows,
    graph_data,
    passport_data,
    queue_data,
    saved_rows,
    summary_data,
)
from bank.lab_sandbox_models import LabSandboxRun
from bank.models import AuditEntry, ReplayRun, World
from bank.release_policy import require_private_compute, require_run_write, require_sandbox_work
from bank.services import Conflict, require_free_world


def require_researcher(user):
    if not user.groups.filter(name="researcher").exists():
        raise PermissionDenied("researcher_required")


def owned_run(request, run_id):
    require_researcher(request.user)
    return get_object_or_404(ReplayRun, pk=run_id, owner=request.user)


def analysis_filters(request):
    params = request.query_params
    allowed = {
        "from",
        "to",
        "amount_min_minor",
        "amount_max_minor",
        "scenario",
        "decision",
        "episode",
        "offset",
        "limit",
        "export",
        "left",
        "right",
        "focus_event",
    }
    if set(params) - allowed:
        raise serializers.ValidationError("unknown_filter")
    result = {}
    for name in ("from", "to"):
        value = params.get(name)
        if value:
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError as exc:
                raise serializers.ValidationError("invalid_time_filter") from exc
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise serializers.ValidationError("timezone_required")
            result[name] = parsed.isoformat()
    if (
        result.get("from")
        and result.get("to")
        and datetime.fromisoformat(result["from"]) > datetime.fromisoformat(result["to"])
    ):
        raise serializers.ValidationError("invalid_time_range")
    for name in ("amount_min_minor", "amount_max_minor"):
        if name in params:
            result[name] = serializers.IntegerField(min_value=0).run_validation(params[name])
    if (
        result.get("amount_min_minor") is not None
        and result.get("amount_max_minor") is not None
        and result["amount_min_minor"] > result["amount_max_minor"]
    ):
        raise serializers.ValidationError("invalid_amount_range")
    if params.get("scenario"):
        result["scenario"] = serializers.ChoiceField(
            choices=["ato", "social_engineering", "legitimate"]
        ).run_validation(params["scenario"])
    if params.get("decision"):
        result["decision"] = serializers.ChoiceField(choices=["flagged", "unflagged"]).run_validation(
            params["decision"]
        )
    if params.get("episode"):
        result["episode"] = str(serializers.UUIDField().run_validation(params["episode"]))
    if params.get("focus_event"):
        result["focus_event"] = str(serializers.UUIDField().run_validation(params["focus_event"]))
    return result


@api_view(["GET"])
def passport(request, run_id):
    run = owned_run(request, run_id)
    return Response(passport_data(run, saved_rows(run)))


@api_view(["GET"])
def events(request, run_id):
    run = owned_run(request, run_id)
    filters = analysis_filters(request)
    rows = filter_rows(saved_rows(run), filters)
    offset = serializers.IntegerField(min_value=0, max_value=30000).run_validation(
        request.query_params.get("offset", 0)
    )
    limit = serializers.IntegerField(min_value=1, max_value=500).run_validation(request.query_params.get("limit", 100))
    if request.query_params.get("export") == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(
            ("run_id", "position", "event_id", "occurred_at", "amount_minor", "scenario", "is_fraud", "rules_flagged")
        )
        for row in rows[:30000]:
            writer.writerow(
                (
                    str(run.pk),
                    row["position"],
                    row["event"]["event_id"],
                    row["event"]["occurred_at"],
                    row["event"]["money"]["amount_minor"],
                    row["truth"].get("scenario"),
                    row["truth"].get("is_fraud"),
                    row["assessment"]["rules"]["flagged"],
                )
            )
        response = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="lab-{run.pk}-events.csv"'
        response["X-Total-Count"] = str(len(rows))
        return response
    if "export" in request.query_params:
        raise serializers.ValidationError("invalid_export")
    return Response(
        {
            "run_id": str(run.pk),
            "total": run.total,
            "selected": len(rows),
            "offset": offset,
            "limit": limit,
            "filters": filters,
            "rows": rows[offset : offset + limit],
        }
    )


@api_view(["GET"])
def event_detail(request, run_id, event_id):
    rows = saved_rows(owned_run(request, run_id))
    for index, row in enumerate(rows):
        if row["event"]["event_id"] == str(event_id):
            return Response(
                {**row, "context": {"previous": rows[max(0, index - 3) : index], "next": rows[index + 1 : index + 4]}}
            )
    from django.http import Http404

    raise Http404()


@api_view(["GET"])
def episode_detail(request, run_id, episode_id):
    run = owned_run(request, run_id)
    rows = saved_rows(run)
    selected = [row for row in rows if row["truth"].get("episode_id") == str(episode_id)]
    if not selected:
        from django.http import Http404

        raise Http404()
    first_position = selected[0]["position"]
    return Response(
        {
            "run_id": str(run.pk),
            "episode_id": str(episode_id),
            "rows": selected,
            "prior_observations": [
                {"position": row["position"], "event": row["event"], "assessment": row["assessment"]}
                for row in rows[max(0, first_position - 5) : first_position]
            ],
            "truth_scope": "research_only_after_decision",
        }
    )


@api_view(["GET"])
def graph(request, run_id):
    run = owned_run(request, run_id)
    filters = analysis_filters(request)
    if not filters.get("focus_event"):
        raise serializers.ValidationError("focus_event_required")
    try:
        return Response(graph_data(run, filter_rows(saved_rows(run), filters), filters["focus_event"]))
    except ValueError as exc:
        raise serializers.ValidationError(str(exc)) from exc


@api_view(["GET"])
def compare(request):
    require_researcher(request.user)
    left_id = serializers.UUIDField().run_validation(request.query_params.get("left"))
    right_id = serializers.UUIDField().run_validation(request.query_params.get("right"))
    left = owned_run(request, left_id)
    right = owned_run(request, right_id)
    filters = analysis_filters(request)
    left_rows = filter_rows(saved_rows(left), filters)
    right_rows = filter_rows(saved_rows(right), filters)
    same_generator = left.manifest.get("generator") == right.manifest.get("generator")
    compared_fields = {
        "run_size": (left.config.get("n"), right.config.get("n")),
        "fraud_ratio": (left.config.get("fraud_ratio"), right.config.get("fraud_ratio")),
        "seed": (left.config.get("seed"), right.config.get("seed")),
        "clients": (left.config.get("clients"), right.config.get("clients")),
        "ato_fraction": (left.config.get("ato_fraction"), right.config.get("ato_fraction")),
        "duration_days": (left.config.get("duration_days"), right.config.get("duration_days")),
        "mode": (left.config.get("mode"), right.config.get("mode")),
        "artifact_id": (left.config.get("artifact_id"), right.config.get("artifact_id")),
        "fraud_scenario": (left.manifest.get("fraud_scenario", "mixed"), right.manifest.get("fraud_scenario", "mixed")),
        "data_role": (
            left.manifest.get("data_role", left.manifest.get("purpose")),
            right.manifest.get("data_role", right.manifest.get("purpose")),
        ),
    }
    warnings = ([] if same_generator else ["generator_versions_differ"]) + [
        f"different_{name}" for name, (first, second) in compared_fields.items() if first != second
    ]
    if len(left_rows) != len(right_rows):
        warnings.append("different_selected_sizes")
    warnings.append("same_seed_does_not_prove_event_pairing")
    return Response(
        {
            "left": summary_data(left, left_rows),
            "right": summary_data(right, right_rows),
            "compatible": {
                "generator": same_generator,
                "filter_basis": True,
                "same_data_role": compared_fields["data_role"][0] == compared_fields["data_role"][1],
            },
            "paired_events": False,
            "warnings": warnings,
            "filters": filters,
        }
    )


@api_view(["POST"])
def sandbox(request, run_id):
    owned_run(request, run_id)
    if not isinstance(request.data, dict) or set(request.data) - {
        "idempotency_key",
        "basis",
        "rules",
        "threshold",
        "hidden_signals",
    }:
        raise serializers.ValidationError("invalid_sandbox_input")
    key = serializers.CharField(min_length=1, max_length=80).run_validation(request.data.get("idempotency_key"))
    basis = request.data.get("basis")
    rules = request.data.get("rules")
    config = {
        "basis": basis,
        "rules": rules,
        "threshold": request.data.get("threshold"),
        "hidden_signals": request.data.get("hidden_signals", []),
    }
    from bank.lab_sandbox_service import checked_source, submit, validate_config

    validate_config(config)
    with transaction.atomic():
        run = get_object_or_404(ReplayRun.objects.select_for_update(), pk=run_id, owner=request.user)
        require_sandbox_work(run, config)
        rows, source_hash = checked_source(run)
        record, created = submit(run, key, config, rows=rows, source_hash=source_hash)
    return Response(sandbox_record_data(record), status=202 if created else 200)


def sandbox_record_data(record):
    state = record.state
    if state in ("queued", "running"):
        from procrastinate.contrib.django.models import ProcrastinateJob

        job = (
            ProcrastinateJob.objects.filter(
                task_name="bank.sandbox", args__sandbox_id=str(record.pk), status="doing"
            )
            .select_related("worker")
            .order_by("-id")
            .first()
        )
        if job and (not job.worker or job.worker.last_heartbeat < timezone.now() - timedelta(seconds=15)):
            state = "interrupted"
    return {
        "id": str(record.pk),
        "run_id": str(record.source_id),
        "state": state,
        "input_version": record.input_version,
        "source_sha256": record.source_sha256,
        "config": record.config,
        "result": record.result if record.state == "succeeded" else None,
        "error": record.error or None,
        "created_at": record.created_at,
        "started_at": record.started_at,
        "finished_at": record.finished_at,
        "retry_of": str(record.retry_of_id) if record.retry_of_id else None,
        "resource_usage": record.resource_usage or None,
    }


@api_view(["GET"])
def sandbox_detail(request, sandbox_id):
    require_researcher(request.user)
    record = get_object_or_404(LabSandboxRun, pk=sandbox_id, source__owner=request.user)
    return Response(sandbox_record_data(record))


@api_view(["GET"])
def sandbox_list(request, run_id):
    run = owned_run(request, run_id)
    return Response([sandbox_record_data(record) for record in run.sandbox_runs.order_by("-created_at")[:100]])


@api_view(["POST"])
def sandbox_cancel(request, sandbox_id):
    require_researcher(request.user)
    if request.data not in ({}, None):
        raise serializers.ValidationError("invalid_cancel_input")
    with transaction.atomic():
        record = get_object_or_404(LabSandboxRun.objects.select_for_update(), pk=sandbox_id, source__owner=request.user)
        require_run_write(record.source)
        if record.state in ("queued", "running"):
            record.state = "cancelled"
            record.execution_token = None
            record.finished_at = timezone.now()
            record.save(update_fields=["state", "execution_token", "finished_at"])
    return Response(sandbox_record_data(record))


@api_view(["POST"])
def sandbox_retry(request, sandbox_id):
    require_researcher(request.user)
    if not isinstance(request.data, dict) or set(request.data) != {"idempotency_key"}:
        raise serializers.ValidationError("invalid_retry_input")
    key = serializers.CharField(min_length=1, max_length=80).run_validation(request.data["idempotency_key"])
    from bank.lab_sandbox_service import checked_source, submit

    with transaction.atomic():
        old = get_object_or_404(
            LabSandboxRun.objects.select_for_update(of=("self",)), pk=sandbox_id, source__owner=request.user
        )
        run = ReplayRun.objects.select_for_update().get(pk=old.source_id)
        require_sandbox_work(run, old.config)
        interrupted = sandbox_record_data(old)["state"] == "interrupted"
        if old.state not in ("failed", "cancelled") and not interrupted:
            raise Conflict("retry_requires_failed_or_cancelled")
        rows, source_hash = checked_source(run)
        if source_hash != old.source_sha256:
            raise Conflict("sandbox_source_changed")
        if interrupted:
            old.state = "failed"
            old.error = "worker_interrupted"
            old.execution_token = None
            old.finished_at = timezone.now()
            old.save(update_fields=["state", "error", "execution_token", "finished_at"])
        new, created = submit(
            run,
            key,
            old.config,
            rows=rows,
            source_hash=source_hash,
            input_version=old.input_version,
            retry_of=old,
        )
    return Response(sandbox_record_data(new), status=202 if created else 200)


@api_view(["POST"])
def queue(request, run_id):
    run = owned_run(request, run_id)
    if not isinstance(request.data, dict) or set(request.data) - {"capacity", "order", "cutoff"}:
        raise serializers.ValidationError("invalid_queue_input")
    capacity = serializers.IntegerField(min_value=0, max_value=30000).run_validation(request.data.get("capacity"))
    order = request.data.get("order", "arrival")
    cutoff = request.data.get("cutoff")
    if cutoff is not None:
        try:
            stamp = datetime.fromisoformat(cutoff)
        except (ValueError, TypeError) as exc:
            raise serializers.ValidationError("invalid_cutoff") from exc
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise serializers.ValidationError("timezone_required")
        cutoff = stamp.isoformat()
    try:
        return Response(queue_data(run, saved_rows(run), capacity, order, cutoff))
    except ValueError as exc:
        raise serializers.ValidationError(str(exc)) from exc


class RunInput(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=80)
    n = serializers.IntegerField(min_value=1, max_value=30000)
    seed = serializers.IntegerField(min_value=0, max_value=2147483647)
    fraud_ratio = serializers.ChoiceField(choices=["0.01", "0.05", "0.1"])
    duration_days = serializers.IntegerField(min_value=1, max_value=365)
    clients = serializers.IntegerField(min_value=2, max_value=300)
    mode = serializers.ChoiceField(choices=["analytical", "banking"])
    pace_per_second = serializers.IntegerField(min_value=1, max_value=100)
    artifact_id = serializers.CharField(allow_null=True, default=None)


def _history_cursor(run):
    payload = {"created_at": run.created_at.isoformat() if run.created_at else None, "id": str(run.pk)}
    return base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")


def _decode_history_cursor(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 512 or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise serializers.ValidationError("invalid_history_cursor")
    try:
        payload = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        if not isinstance(payload, dict) or set(payload) != {"created_at", "id"}:
            raise ValueError("invalid cursor shape")
        run_id = UUID(payload["id"])
        stamp = datetime.fromisoformat(payload["created_at"]) if payload["created_at"] is not None else None
        if stamp is not None and (stamp.tzinfo is None or stamp.utcoffset() is None):
            raise ValueError("naive cursor")
    except (TypeError, ValueError, UnicodeDecodeError, binascii.Error) as exc:
        raise serializers.ValidationError("invalid_history_cursor") from exc
    return stamp, run_id


def run_data(run):
    state = run.state
    from procrastinate.contrib.django.models import ProcrastinateJob

    job = (
        ProcrastinateJob.objects.filter(
            task_name="bank.replay",
            args__run_id=str(run.pk),
            args__generation=run.generation,
            args__position=run.position,
            status="doing",
        )
        .select_related("worker")
        .first()
    )
    if (
        state in ("queued", "running")
        and job
        and (not job.worker or job.worker.last_heartbeat < timezone.now() - timedelta(seconds=15))
    ):
        state = "interrupted"
    return {
        "id": str(run.pk),
        "state": state,
        "position": run.position,
        "total": run.total,
        "config": run.config,
        "world": str(run.world_id) if run.world_id else None,
        "manifest": run.manifest,
        "metrics": run.metrics,
        "error": run.error,
        "created_at": run.created_at,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "updated_at": run.updated_at,
    }


@api_view(["GET", "POST"])
def runs(request):
    require_researcher(request.user)
    if request.method == "GET":
        if set(request.query_params) - {"cursor", "limit"}:
            raise serializers.ValidationError("invalid_history_filter")
        limit = serializers.IntegerField(min_value=1, max_value=100).run_validation(
            request.query_params.get("limit", 100)
        )
        owned = ReplayRun.objects.filter(owner=request.user)
        total = owned.count()
        if "cursor" in request.query_params:
            stamp, run_id = _decode_history_cursor(request.query_params["cursor"])
            if stamp is None:
                owned = owned.filter(created_at__isnull=True, id__lt=run_id)
            else:
                owned = owned.filter(
                    Q(created_at__lt=stamp) | Q(created_at=stamp, id__lt=run_id) | Q(created_at__isnull=True)
                )
        page = list(owned.order_by(F("created_at").desc(nulls_last=True), "-id")[: limit + 1])
        has_more = len(page) > limit
        page = page[:limit]
        response = Response([run_data(run) for run in page])
        response["X-Lab-Total"] = str(total)
        if has_more:
            response["X-Lab-Next-Cursor"] = _history_cursor(page[-1])
        return response
    require_private_compute()
    serializer = RunInput(data=request.data)
    serializer.is_valid(raise_exception=True)
    config = dict(serializer.validated_data)
    key = config.pop("idempotency_key")
    from bank.detector import available_models

    if config["artifact_id"] and not any(
        m["artifact_id"] == config["artifact_id"] and m["activation_allowed"] for m in available_models()
    ):
        raise serializers.ValidationError("artifact_not_ready")
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        run = ReplayRun.objects.filter(owner=request.user, idempotency_key=key).first()
        if run:
            if run.config != config:
                raise Conflict("idempotency_conflict")
            return Response(run_data(run))
        run = ReplayRun.objects.create(
            owner=request.user, idempotency_key=key, config=config, total=config["n"], created_at=timezone.now()
        )
        from bank.tasks import replay_task

        replay_task.defer(run_id=str(run.pk), generation=0, position=0)
    return Response(run_data(run), status=201)


@api_view(["GET", "POST"])
def run_action(request, run_id, action=None):
    require_researcher(request.user)
    with transaction.atomic():
        queryset = ReplayRun.objects.all()
        if request.method != "GET":
            queryset = queryset.select_for_update()
        run = get_object_or_404(queryset, pk=run_id, owner=request.user)
        if request.method == "GET":
            result = run_data(run)
            result["errors_basis"] = "rules"
            result["results"] = list(
                run.replayresult_set.order_by("position").values("position", "event_id", "assessment", "payment_id")[
                    :500
                ]
            )
            if run.state == "succeeded":
                results = list(run.replayresult_set.order_by("position"))
                truth_rows = run.replaytruth.rows
                result["unknown_truth_labels"] = sum(row.get("is_fraud") is None for row in truth_rows)
                result["errors"] = [
                    {
                        "event_id": str(row.event_id),
                        "scenario": truth["scenario"],
                        "legitimate_kind": truth.get("legitimate_kind"),
                        "actual": truth["is_fraud"],
                        "flagged": row.assessment["rules"]["flagged"],
                    }
                    for row, truth in zip(results, truth_rows, strict=True)
                    if truth.get("is_fraud") is not None and row.assessment["rules"]["flagged"] != truth["is_fraud"]
                ][:500]
            return Response(result)
        require_run_write(run)
        require_private_compute()
        if action == "pause" and run.state in ("queued", "running", "paused"):
            run.generation += 1
            run.state = "paused"
        elif action == "resume" and (run.state in ("paused", "failed") or run_data(run)["state"] == "interrupted"):
            run.state = "queued"
            run.error = ""
            run.finished_at = None
            run.generation += 1
            from bank.tasks import replay_task

            replay_task.defer(run_id=str(run.pk), generation=run.generation, position=run.position)
        elif action == "cancel" and run.state not in ("succeeded", "cancelled"):
            run.generation += 1
            run.state = "cancelled"
            run.finished_at = timezone.now()
        elif action == "cancel" and run.state == "cancelled":
            return Response(run_data(run))
        else:
            raise Conflict("invalid_run_transition")
        run.updated_at = timezone.now()
        run.save(update_fields=["state", "error", "updated_at", "generation", "finished_at"])
        return Response(run_data(run))


@api_view(["GET"])
def overview(request):
    require_researcher(request.user)
    from bank.detector import available_models, metadata_models
    from bank.release_policy import get_release_policy

    execution = get_release_policy()
    private = execution.mode == "private_research"

    return Response(
        {
            "models": available_models() if private else metadata_models(),
            "execution_mode": execution.mode,
            "capabilities": {
                "saved_reads": True,
                "private_compute": private,
                "new_writes": private or (
                    execution.mode == "rules_engineering" and bool(execution.world_ids or execution.run_ids)
                ),
                "model_compute": private,
                "generation": private,
                "replay": private,
                "activation": private,
                "sandbox_rules": private or (execution.mode == "rules_engineering" and bool(execution.run_ids)),
                "world_writes": private or (execution.mode == "rules_engineering" and bool(execution.world_ids)),
                "engineering_world_ids": list(execution.world_ids),
                "engineering_run_ids": list(execution.run_ids),
                "frozen_world_ids": list(execution.frozen_world_ids),
                "frozen_run_ids": list(execution.frozen_run_ids),
            },
            "worlds": list(
                World.objects.order_by("name").values("id", "name", "clock", "artifact_id", "detector_mode")
            ),
            "quality_status": "target_not_met",
            "research_status": "closed",
            "research_reports": [
                {
                    "name": "H1 / порядок",
                    "result": "Нет допустимого рабочего порога",
                    "path": "/api/lab/reports/order/",
                },
                {
                    "name": "H2 / получатели",
                    "result": "Нет допустимого рабочего порога",
                    "path": "/api/lab/reports/recipient/",
                },
                {
                    "name": "H3 / доступ",
                    "result": "Recall 3,49–27,34%; критерии не пройдены во всех 10 группах",
                    "path": "/api/lab/reports/auth/",
                },
            ],
        }
    )


@api_view(["POST"])
def activate(request, world_id):
    require_researcher(request.user)
    require_private_compute()
    from bank.detector import available_models

    if not isinstance(request.data, dict):
        raise serializers.ValidationError("object_required")

    artifact_id, mode = request.data.get("artifact_id"), request.data.get("mode")
    if mode not in ("rules", "ml", "hybrid"):
        raise serializers.ValidationError("invalid_mode")
    with transaction.atomic():
        world = get_object_or_404(World.objects.select_for_update(), pk=world_id)
        require_free_world(world)
        if mode != "rules" and not any(
            m["artifact_id"] == artifact_id and m["activation_allowed"] for m in available_models()
        ):
            raise serializers.ValidationError("artifact_not_ready")
        world.artifact_id, world.detector_mode = artifact_id if mode != "rules" else None, mode
        world.save(update_fields=["artifact_id", "detector_mode"])
        AuditEntry.objects.create(
            world=world,
            actor=request.user,
            kind="detector_activated",
            payload={
                "artifact_id": world.artifact_id,
                "mode": mode,
                "quality_status": "target_not_met",
                "effective_after_sequence": world.sequence,
            },
        )
    return Response(
        {"world": str(world.pk), "artifact_id": world.artifact_id, "mode": mode, "quality_status": "target_not_met"}
    )


@api_view(["GET"])
def report(request, name):
    require_researcher(request.user)
    files = {
        "order": "docs/phase2/ORDER_ABLATION.md",
        "recipient": "docs/phase2/RECIPIENT_HYPOTHESIS.md",
        "auth": "docs/phase2/AUTH_HYPOTHESIS.md",
    }
    if name not in files:
        from django.http import Http404

        raise Http404()
    path = Path(__file__).resolve().parents[1] / files[name]
    return HttpResponse(path.read_text(encoding="utf-8"), content_type="text/plain; charset=utf-8")


urlpatterns = [
    path("api/lab/compare/", compare),
    path("api/lab/sandbox/<uuid:sandbox_id>/", sandbox_detail),
    path("api/lab/sandbox/<uuid:sandbox_id>/cancel/", sandbox_cancel),
    path("api/lab/sandbox/<uuid:sandbox_id>/retry/", sandbox_retry),
    path("api/lab/reports/<str:name>/", report),
    path("api/lab/runs/", runs),
    path("api/lab/", overview),
    path("api/lab/runs/<uuid:run_id>/passport/", passport),
    path("api/lab/runs/<uuid:run_id>/events/<uuid:event_id>/", event_detail),
    path("api/lab/runs/<uuid:run_id>/events/", events),
    path("api/lab/runs/<uuid:run_id>/episodes/<uuid:episode_id>/", episode_detail),
    path("api/lab/runs/<uuid:run_id>/graph/", graph),
    path("api/lab/runs/<uuid:run_id>/sandbox/", sandbox),
    path("api/lab/runs/<uuid:run_id>/sandboxes/", sandbox_list),
    path("api/lab/runs/<uuid:run_id>/queue/", queue),
    path("api/lab/runs/<uuid:run_id>/", run_action),
    path("api/lab/runs/<uuid:run_id>/<str:action>/", run_action),
    path("api/lab/worlds/<uuid:world_id>/activate/", activate),
]
