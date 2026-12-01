"""Read-only analyst breakdown of a saved native B179 assessment."""

import json
import math
from hashlib import file_digest
from pathlib import Path
from tempfile import NamedTemporaryFile

from django.conf import settings
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from bank.analyst import analyst_required
from bank.financial_deployment import B0_BYTES, B0_SHA256, B0_THRESHOLD, _load_model, _model_bytes, _native_runtime
from bank.financial_prefix import SCHEMA, project_snapshot, snapshot_hash
from bank.models import Payment
from bank.release_policy import get_release_policy
from scripts.phase4.event_prefix_v2 import PREFIX_FEATURE_NAMES

# The pinned booster accumulates trees and per-column SHAP terms in float32
# in different orders. These absolute bounds precede measurement on the panel.
MARGIN_ATOL = 5e-5
SCORE_ATOL = 2e-7


def unavailable(reason, message):
    return {"status": "unavailable", "reason": reason, "message": message}


def _write_receipt(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Windows cannot replace an open temporary. Readers see only fully written JSON.
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete_on_close=False) as stream:
        temporary = Path(stream.name)
        json.dump({"sha256": snapshot_hash(body), "body": body}, stream, allow_nan=False)
        stream.close()
        temporary.replace(path)


def explain_payment(payment_id, assessment):
    if not isinstance(assessment, dict):
        return unavailable("not_b179", "Для этой операции не сохранена оценка B179.")
    if assessment.get("detector") == "financial-rules.v1" or (
        assessment.get("model_status") == "not_active"
        and assessment.get("artifact_id") is None
        and assessment.get("model_score") is None
        and isinstance(assessment.get("rules"), dict)
    ):
        return unavailable("rules_only", "Для этой операции сохранён только результат проверки по правилам.")
    if assessment.get("projector_version") != SCHEMA or assessment.get("detector") != "financial-xgboost.v1":
        return unavailable("not_b179", "Для этой операции не сохранена оценка B179.")
    score = assessment.get("model_score")
    if assessment.get("model_status") != "ready" or score is None:
        return unavailable("not_scored", "Модель не оценивала эту операцию.")
    if type(score) not in (int, float) or not 0 <= score <= 1 or assessment.get("score") != score:
        return unavailable("score_mismatch", "Сохранённая оценка модели не прошла сверку.")
    config = assessment.get("policy_config") or {}
    artifact = config.get("artifact") if isinstance(config, dict) else None
    if (
        not isinstance(artifact, dict)
        or config.get("feature_schema") != SCHEMA
        or artifact.get("feature_names") != list(PREFIX_FEATURE_NAMES)
        or artifact.get("sha256") != B0_SHA256
        or config.get("threshold") != B0_THRESHOLD
        or config.get("xgboost_version") != "3.4.1"
        or artifact.get("xgboost_version") != config["xgboost_version"]
        or config.get("numpy_version") != "2.5.3"
    ):
        return unavailable("model_mismatch", "Сохранённое описание модели не совпадает с версией B179.")
    snapshot = assessment.get("input_snapshot")
    digest = assessment.get("input_snapshot_sha256")
    if not isinstance(snapshot, dict) or not digest:
        return unavailable("missing_snapshot", "Для операции не сохранён исходный снимок.")
    candidate = snapshot.get("candidate")
    if (
        not isinstance(candidate, dict)
        or candidate.get("instruction_id") != str(payment_id)
        or snapshot_hash(snapshot) != digest
    ):
        return unavailable("snapshot_mismatch", "Снимок не прошёл сверку с сохранённой операцией.")
    missing_model = unavailable("missing_artifact", "Закреплённый файл модели отсутствует или изменился.")
    try:
        model_path = (Path(settings.BASE_DIR) / artifact["path"]).resolve()
        model_path.relative_to(Path(settings.BASE_DIR).resolve())
        if not model_path.is_file() or model_path.stat().st_size != B0_BYTES:
            return missing_model
        # A read-only host checks content identity without importing XGBoost or loading a booster.
        with model_path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != B0_SHA256:
                return missing_model
    except OSError, KeyError, TypeError, ValueError:
        return missing_model
    directory = Path(
        getattr(settings, "SAFEFLOW_EXPLANATION_DIR", Path(settings.BASE_DIR) / ".local/b179-explanations-v1")
    )
    path = directory / (digest + ".json")
    binding = {
        "method_version": "b179-treeshap.v1",
        "payment_id": str(payment_id),
        "snapshot_sha256": digest,
        "model_sha256": B0_SHA256,
        "deployment_sha256": config.get("deployment_hash"),
        "feature_sha256": snapshot_hash(assessment.get("features")),
    }
    try:
        receipt = json.loads(path.read_bytes())
    except FileNotFoundError:
        receipt = None
    except OSError, ValueError:
        return unavailable("invalid_receipt", "Не удалось прочитать сохранённый разбор.")
    if receipt is not None:
        try:
            body = receipt["body"]
            if snapshot_hash(body) != receipt["sha256"]:
                raise ValueError
            result = body["result"]
            if body["binding"] != binding:
                return unavailable("feature_mismatch", "Привязка сохранённого разбора к модели и входам изменилась.")
            if result["score"] != score:
                return unavailable("score_mismatch", "Оценка сохранённого разбора расходится с оценкой операции.")
            return result
        except ValueError, KeyError, TypeError:
            return unavailable("invalid_receipt", "Сохранённый разбор не прошёл проверку целостности.")
    if get_release_policy().mode != "private_research":
        return unavailable("not_prepared", "Для этого снимка ещё не подготовлен проверенный разбор.")
    try:
        raw = _model_bytes(artifact)
    except ValueError, TypeError:
        return missing_model
    result = _calculate(snapshot, digest, assessment, config, raw, score)
    if result["status"] == "available":
        try:
            _write_receipt(path, {"binding": binding, "result": result})
        except OSError:
            return unavailable("storage_unavailable", "Не удалось сохранить проверенный разбор.")
    return result


def _calculate(snapshot, digest, assessment, config, raw, score):
    try:
        features = project_snapshot(snapshot, digest)
    except KeyError, TypeError, IndexError, ValueError, OverflowError:
        return unavailable("snapshot_mismatch", "Исходный снимок не прошёл проверку структуры и времени.")
    if features != assessment.get("features"):
        return unavailable("feature_mismatch", "Сохранённые входы не совпадают с исходным снимком.")
    try:
        _native_runtime(config)
        model = _load_model(raw, config["xgboost_version"])
    except ImportError, ValueError:
        return unavailable("runtime_mismatch", "Недоступна закреплённая версия среды расчёта B179.")
    import numpy as np
    import xgboost

    vector = np.array([[features[name] for name in PREFIX_FEATURE_NAMES]], dtype=np.float64)
    matrix = xgboost.DMatrix(vector, missing=np.nan, nthread=1)
    booster = model.get_booster()
    terms = booster.predict(matrix, pred_contribs=True, approx_contribs=False)[0].tolist()
    margin = float(booster.predict(matrix, output_margin=True)[0])
    if len(terms) != 180 or not math.isclose(math.fsum(terms), margin, rel_tol=0, abs_tol=MARGIN_ATOL):
        return unavailable("margin_mismatch", "Сумма базы и вкладов расходится с внутренним выходом модели.")
    if not math.isclose(1 / (1 + math.exp(-margin)), score, rel_tol=0, abs_tol=SCORE_ATOL):
        return unavailable("score_mismatch", "Оценка по исходному снимку расходится с сохранённой оценкой.")
    return {
        "status": "available",
        "method": "TreeSHAP",
        "method_version": "b179-treeshap.v1",
        "model_sha256": B0_SHA256,
        "snapshot_sha256": digest,
        "xgboost_version": config["xgboost_version"],
        "numpy_version": config["numpy_version"],
        "base_value": terms[-1],
        "contributions": dict(zip(PREFIX_FEATURE_NAMES, terms[:-1], strict=True)),
        "raw_margin": margin,
        "score": score,
        "margin_absolute_tolerance": MARGIN_ATOL,
        "score_absolute_tolerance": SCORE_ATOL,
    }


@api_view(["GET"])
def explanation_view(request, payment_id):
    analyst_required(request.user)
    payment = get_object_or_404(Payment.objects.only("id", "assessment"), pk=payment_id)
    return Response(explain_payment(payment.pk, payment.assessment))
