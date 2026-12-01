"""Bounded educational generation; it never trains or moves banking money."""

import hashlib
from decimal import Decimal, InvalidOperation

from django.contrib.auth import get_user_model
from django.db import transaction
from django.urls import path
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from bank.models import LabPreset, ReplayRun
from bank.release_policy import require_private_compute, require_run_write
from bank.services import Conflict


class GenerationInput(serializers.Serializer):
    n = serializers.IntegerField(min_value=1, max_value=30000, default=300)
    seed = serializers.IntegerField(min_value=0, max_value=2147483647, default=42)
    fraud_ratio = serializers.ChoiceField(choices=["0", "0.01", "0.05", "0.1"], default="0.05")
    duration_days = serializers.IntegerField(min_value=1, max_value=365, default=30)
    clients = serializers.IntegerField(min_value=2, max_value=300, default=30)
    fraud_scenario = serializers.ChoiceField(choices=["mixed", "ato", "social_engineering"], default="mixed")
    ato_fraction = serializers.CharField(allow_null=True, required=False)

    def validate(self, attrs):
        fraction = attrs.get("ato_fraction")
        if fraction is None:
            attrs.pop("ato_fraction", None)
            return attrs
        try:
            parsed = Decimal(fraction)
        except InvalidOperation as exc:
            raise serializers.ValidationError("invalid_ato_fraction") from exc
        if not parsed.is_finite() or not 0 <= parsed <= 1 or attrs["fraud_scenario"] != "mixed":
            raise serializers.ValidationError("ato_fraction_requires_mixed_and_range_0_1")
        return attrs

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) - set(self.fields):
            raise serializers.ValidationError("unexpected_generation_fields")
        return super().to_internal_value(data)


class GenerationRequest(serializers.Serializer):
    idempotency_key = serializers.CharField(max_length=80)
    config = GenerationInput()


class PresetInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    config = GenerationInput()


@api_view(["GET", "POST"])
def presets(request):
    from bank.lab import require_researcher

    require_researcher(request.user)
    if request.method == "GET":
        return Response(
            {
                "builtins": [
                    {"name": name, "config": {"fraud_scenario": mode}}
                    for name, mode in (
                        ("Смешанный поток", "mixed"),
                        ("Захват аккаунта", "ato"),
                        ("Перевод под влиянием обмана", "social_engineering"),
                    )
                ],
                "saved": list(
                    LabPreset.objects.filter(owner=request.user)
                    .order_by("-created_at")
                    .values("id", "name", "config", "created_at")
                ),
            }
        )
    require_private_compute()
    body = PresetInput(data=request.data)
    body.is_valid(raise_exception=True)
    saved = LabPreset.objects.create(owner=request.user, **body.validated_data)
    return Response({"id": str(saved.pk), "name": saved.name, "config": saved.config}, status=201)


class SeriesInput(GenerationRequest):
    parameter = serializers.ChoiceField(choices=["fraud_ratio", "duration_days", "clients"])
    values = serializers.ListField(child=serializers.JSONField(), min_length=2, max_length=4)
    seeds = serializers.ListField(
        child=serializers.IntegerField(min_value=0, max_value=2147483647), min_length=1, max_length=3
    )


@api_view(["POST"])
def series(request):
    from bank.lab import require_researcher, run_data
    from bank.tasks import replay_task

    require_researcher(request.user)
    require_private_compute()
    body = SeriesInput(data=request.data)
    body.is_valid(raise_exception=True)
    plan = body.validated_data
    if len(set(map(str, plan["values"]))) != len(plan["values"]) or len(set(plan["seeds"])) != len(plan["seeds"]):
        raise serializers.ValidationError("series_values_and_seeds_must_be_unique")
    configs = []
    for value in plan["values"]:
        for seed in plan["seeds"]:
            checked = GenerationInput(data=plan["config"] | {plan["parameter"]: value, "seed": seed})
            checked.is_valid(raise_exception=True)
            configs.append(
                dict(checked.validated_data)
                | {
                    "mode": "analytical",
                    "pace_per_second": 100,
                    "artifact_id": None,
                    "purpose": "development_series",
                    "series_id": hashlib.sha256(plan["idempotency_key"].encode()).hexdigest(),
                    "batch_generation": True,
                    "series_plan": {
                        "parameter": plan["parameter"],
                        "values": plan["values"],
                        "seeds": plan["seeds"],
                        "max_attempts": 30000,
                        "stop": "declared_runs_only",
                    },
                }
            )
    if sum(config["n"] for config in configs) > 30000:
        raise serializers.ValidationError("series_total_limit_30000")
    runs, created = [], False
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        for index, config in enumerate(configs):
            key = "series-" + hashlib.sha256(f"{plan['idempotency_key']}:{index}".encode()).hexdigest()
            run = ReplayRun.objects.filter(owner=request.user, idempotency_key=key).first()
            if run:
                if run.config != config:
                    raise Conflict("idempotency_conflict")
            else:
                run = ReplayRun.objects.create(
                    owner=request.user, idempotency_key=key, config=config, total=config["n"]
                )
                replay_task.defer(run_id=str(run.pk), generation=0, position=0)
                created = True
            runs.append(run_data(run))
    return Response(
        {"runs": runs, "plan": configs[0]["series_plan"], "paired_events": False}, status=201 if created else 200
    )


@api_view(["POST"])
def generation_run(request):
    from bank.lab import require_researcher, run_data
    from bank.tasks import replay_task

    require_researcher(request.user)
    require_private_compute()
    body = GenerationRequest(data=request.data)
    body.is_valid(raise_exception=True)
    config = dict(body.validated_data["config"]) | {
        "mode": "analytical",
        "pace_per_second": 100,
        "artifact_id": None,
        "purpose": "educational",
        "batch_generation": True,
    }
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        key = body.validated_data["idempotency_key"]
        run = ReplayRun.objects.filter(owner=request.user, idempotency_key=key).first()
        if run:
            if run.config != config:
                raise Conflict("idempotency_conflict")
            return Response(run_data(run))
        run = ReplayRun.objects.create(owner=request.user, idempotency_key=key, config=config, total=config["n"])
        replay_task.defer(run_id=str(run.pk), generation=0, position=0)
    return Response(run_data(run), status=201)


@api_view(["POST"])
def probe(request):
    from bank.lab import require_researcher, run_data

    require_researcher(request.user)
    require_private_compute()
    body = GenerationRequest(data=request.data)
    body.is_valid(raise_exception=True)
    config = dict(body.validated_data["config"])
    if config["n"] > 500:
        raise serializers.ValidationError("probe_limit_500")
    config.update(mode="analytical", pace_per_second=100, artifact_id=None, purpose="educational_probe")
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        key = body.validated_data["idempotency_key"]
        existing = ReplayRun.objects.filter(owner=request.user, idempotency_key=key).first()
        if existing:
            if existing.config != config:
                raise Conflict("idempotency_conflict")
            return Response(run_data(existing))
        run = ReplayRun.objects.create(owner=request.user, idempotency_key=key, config=config, total=config["n"])
        complete_generation(run)
        run.refresh_from_db()
    return Response(run_data(run), status=201)


def prepare_generation(run_config):
    """Compute a generation snapshot without holding a database transaction."""
    require_private_compute()
    import hashlib
    import importlib.metadata
    import json
    import platform
    from pathlib import Path

    from bank.detector import evaluate
    from safeflow.evaluation import classification_metrics
    from safeflow.features import feature_rows
    from safeflow.generator import GeneratorConfig, generate
    from safeflow.rules import RuleConfig, evaluate_rules

    config = GeneratorConfig(
        **{key: run_config[key] for key in ("n", "seed", "fraud_ratio", "duration_days", "clients")}
    )
    dataset = generate(config, fraud_scenario=run_config["fraud_scenario"], ato_fraction=run_config.get("ato_fraction"))
    rows = feature_rows(dataset.events)
    base = evaluate(dataset.events[:1], None)
    rules_config = RuleConfig()
    assessments = [
        base
        | {
            "features": row,
            "rules": evaluate_rules(row, rules_config),
            "rules_config": rules_config.model_dump(mode="json"),
        }
        for row in rows
    ]
    events = [event.model_dump(mode="json") for event in dataset.events]
    truth = [row.model_dump(mode="json") for row in dataset.truth]
    from bank.lab_analysis import canonical_sha256

    manifest = {
        "generator": "generator.v2-mixture"
        if run_config.get("ato_fraction") is not None
        else ("generator.v2" if run_config["fraud_scenario"] == "mixed" else "generator.v2-scenario"),
        "features_version": "features.v2",
        "purpose": run_config["purpose"],
        "config": config.model_dump(mode="json"),
        "fraud_scenario": run_config["fraud_scenario"],
        "ato_fraction": run_config.get("ato_fraction"),
        "mixture_semantics": "attempt_count_half_up_then_app_remainder"
        if run_config.get("ato_fraction") is not None
        else "legacy_alternating_episode_blocks_or_single_mechanism",
        "events_sha256": hashlib.sha256(json.dumps(events, sort_keys=True).encode()).hexdigest(),
        "truth_sha256": canonical_sha256(truth),
        "assessments_sha256": canonical_sha256(assessments),
        "world": dataset.world,
        "quality_status": "diagnostic_only",
        "training": "not_performed",
        "series_plan": run_config.get("series_plan"),
        "series_id": run_config.get("series_id"),
        "python": platform.python_version(),
        "packages": {
            name: importlib.metadata.version(name)
            for name in ("Django", "numpy", "pydantic", "scikit-learn", "procrastinate")
        },
        "source_hashes": {
            name: hashlib.sha256((Path(__file__).resolve().parents[1] / name).read_bytes()).hexdigest()
            for name in (
                "safeflow/generator.py",
                "safeflow/features.py",
                "safeflow/rules.py",
                "safeflow/contracts.py",
                "safeflow/evaluation.py",
                "bank/detector.py",
                "bank/lab_generation.py",
            )
        },
    }
    metrics = {
        "rules": classification_metrics([row.is_fraud for row in dataset.truth], [row["rules"] for row in assessments])
    }
    return {
        "events": events,
        "truth": truth,
        "assessments": [
            (event.event_id, assessment) for event, assessment in zip(dataset.events, assessments, strict=True)
        ],
        "manifest": manifest,
        "metrics": metrics,
    }


def publish_generation(run, prepared):
    """Publish one complete snapshot after the caller has fenced the run."""
    require_run_write(run)
    require_private_compute()
    from django.utils import timezone

    from bank.models import ReplayResult, ReplayTruth

    if len(prepared["events"]) != run.total or run.position != 0 or run.events:
        raise ValueError("generation_publish_requires_empty_run")
    ReplayTruth.objects.create(run=run, rows=prepared["truth"])
    ReplayResult.objects.bulk_create(
        [
            ReplayResult(run=run, position=index, event_id=event_id, assessment=assessment)
            for index, (event_id, assessment) in enumerate(prepared["assessments"])
        ],
        batch_size=1000,
    )
    run.events = prepared["events"]
    run.manifest = prepared["manifest"]
    run.metrics = prepared["metrics"]
    run.position = len(prepared["events"])
    run.state = "succeeded"
    run.finished_at = run.updated_at = timezone.now()
    run.save()


def complete_generation(run):
    """Synchronous small probe; caller owns its short transaction."""
    require_run_write(run)
    require_private_compute()
    from django.utils import timezone

    run.started_at = run.started_at or timezone.now()
    publish_generation(run, prepare_generation(run.config))


urlpatterns = [
    path("api/lab/generation/runs/", generation_run),
    path("api/lab/generation/probe/", probe),
    path("api/lab/generation/presets/", presets),
    path("api/lab/generation/series/", series),
]
