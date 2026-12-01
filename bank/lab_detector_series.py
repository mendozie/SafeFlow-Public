"""Bounded, durable detector variants on saved completed laboratory runs."""

import math
from uuid import NAMESPACE_URL, uuid5

from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.urls import path
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from bank.lab import require_researcher, sandbox_record_data
from bank.lab_sandbox_service import checked_source, submit
from bank.models import LabSandboxRun, ReplayRun
from bank.release_policy import require_private_compute
from bank.services import Conflict
from safeflow.rules import RuleConfig

VERSION = "lab.detector-series.v1"
MAX_WORK = 120_000


def _input(data):
    if not isinstance(data, dict) or set(data) - {
        "idempotency_key",
        "run_ids",
        "parameter",
        "values",
        "basis",
        "rules",
        "threshold",
    }:
        raise serializers.ValidationError("invalid_series_input")
    key = serializers.CharField(min_length=1, max_length=80).run_validation(data.get("idempotency_key"))
    run_ids = serializers.ListField(child=serializers.UUIDField(), min_length=1, max_length=3).run_validation(
        data.get("run_ids")
    )
    if len(set(run_ids)) != len(run_ids):
        raise serializers.ValidationError("duplicate_run_ids")
    parameter = serializers.ChoiceField(
        choices=["threshold", "amount_threshold_rub", "velocity_count_1h"]
    ).run_validation(data.get("parameter"))
    basis = serializers.ChoiceField(choices=["rules", "ml", "hybrid"]).run_validation(data.get("basis"))
    values = data.get("values")
    if not isinstance(values, list) or not 2 <= len(values) <= 4:
        raise serializers.ValidationError("two_to_four_values_required")
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
        raise serializers.ValidationError("finite_numeric_values_required")
    if parameter == "threshold":
        if basis == "rules" or any(not 0 <= value <= 1 for value in values):
            raise serializers.ValidationError("invalid_threshold_series")
        values = [float(value) for value in values]
    elif parameter == "velocity_count_1h":
        if basis == "ml" or any(type(value) is not int or value < 1 for value in values):
            raise serializers.ValidationError("invalid_velocity_series")
    else:
        if basis == "ml" or any(value <= 0 for value in values):
            raise serializers.ValidationError("invalid_amount_series")
        values = [float(value) for value in values]
    if len(set(values)) != len(values):
        raise serializers.ValidationError("duplicate_values")
    if data.get("rules") is not None and not isinstance(data["rules"], dict):
        raise serializers.ValidationError("invalid_base_rules")
    if basis == "ml" and data.get("rules") is not None:
        raise serializers.ValidationError("rules_not_used_by_ml")
    if basis == "rules" and data.get("threshold") is not None:
        raise serializers.ValidationError("threshold_not_used_by_rules")
    threshold = data.get("threshold")
    if threshold is not None and (
        type(threshold) not in (int, float) or not math.isfinite(threshold) or not 0 <= threshold <= 1
    ):
        raise serializers.ValidationError("invalid_base_threshold")
    if basis == "hybrid" and parameter != "threshold" and threshold is None:
        raise serializers.ValidationError("hybrid_base_threshold_required")
    if basis == "ml" or (basis == "hybrid" and parameter == "threshold" and data.get("rules") is None):
        rules = None if basis == "ml" else RuleConfig().model_dump(mode="json")
    else:
        try:
            rules = RuleConfig(**(data.get("rules") or {})).model_dump(mode="json")
        except (TypeError, ValueError) as exc:
            raise serializers.ValidationError("invalid_base_rules") from exc
    return key, {
        "version": VERSION,
        "run_ids": [str(run_id) for run_id in run_ids],
        "parameter": parameter,
        "values": values,
        "basis": basis,
        "rules": rules,
        "threshold": float(threshold) if threshold is not None else None,
    }


def _variant(plan, value, series_id, variant_index):
    parameter, basis = plan["parameter"], plan["basis"]
    rules = dict(plan["rules"]) if plan["rules"] is not None else None
    threshold = plan["threshold"]
    if parameter == "threshold":
        threshold = value
    else:
        rules[parameter] = value
    return {
        "basis": basis,
        "rules": rules,
        "threshold": threshold,
        "hidden_signals": [],
        "series_id": str(series_id),
        "series_plan": plan,
        "variant_index": variant_index,
    }


@api_view(["GET", "POST"])
def detector_series(request):
    require_researcher(request.user)
    if request.method == "GET":
        queryset = LabSandboxRun.objects.filter(source__owner=request.user, input_version=VERSION).order_by(
            "-created_at", "id"
        )
        total = queryset.count()
        return Response(
            {
                "records": [sandbox_record_data(record) for record in queryset[:100]],
                "total": total,
                "truncated": total > 100,
            }
        )
    require_private_compute()
    key, plan = _input(request.data)
    series_id = uuid5(NAMESPACE_URL, f"{VERSION}:{request.user.pk}:{key}")
    records = []
    created = False
    with transaction.atomic():
        # The series key belongs to the owner, including across disjoint sources.
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        runs = {}
        for run_id in sorted(plan["run_ids"]):
            run = get_object_or_404(ReplayRun.objects.select_for_update(), pk=run_id, owner=request.user)
            rows, source_hash = checked_source(run)
            runs[run_id] = (run, rows, source_hash)
        if sum(len(rows) for _, rows, _ in runs.values()) * len(plan["values"]) > MAX_WORK:
            raise serializers.ValidationError("series_work_limit_exceeded")
        existing = LabSandboxRun.objects.filter(
            source__owner=request.user, input_version=VERSION, config__series_id=str(series_id)
        )
        if any(record.config.get("series_plan") != plan for record in existing):
            raise Conflict("series_idempotency_conflict")
        for run_index, run_id in enumerate(plan["run_ids"]):
            run, rows, source_hash = runs[run_id]
            for value_index, value in enumerate(plan["values"]):
                variant_index = run_index * len(plan["values"]) + value_index
                config = _variant(plan, value, series_id, variant_index)
                child_key = f"ds:{series_id.hex}:{run_index}:{value_index}"
                try:
                    record, new = submit(
                        run, child_key, config, rows=rows, source_hash=source_hash, input_version=VERSION
                    )
                except Conflict as exc:
                    raise Conflict("series_idempotency_conflict") from exc
                records.append(record)
                created = created or new
    return Response(
        {
            "series_id": str(series_id),
            "series_plan": plan,
            "records": [sandbox_record_data(record) for record in records],
            "total": len(records),
            "truncated": False,
        },
        status=202 if created else 200,
    )


urlpatterns = [path("api/lab/detector-series/", detector_series)]
