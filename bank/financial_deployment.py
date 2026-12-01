"""Explicit research-sandbox activation of a hash-bound native model, never pickle."""

import json
import math
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from django.conf import settings

from bank import financial_prefix
from bank.release_policy import require_private_compute
from scripts.phase4.event_policy_projector import FEATURE_NAMES, source_hash
from scripts.phase4.event_prefix_v2 import PREFIX_FEATURE_NAMES

B0_SHA256 = "164a38371e9becc3cf8b6cdad38e5696f0e6f36e29309ae37e27c91b4128805f"
B0_BYTES = 417628
B0_THRESHOLD = 0.8049762032926083


def _native_runtime(config):
    from importlib.metadata import version

    if config.get("xgboost_version") != "3.4.1" or config.get("numpy_version") != "2.5.3":
        raise ValueError("financial_model_runtime_mismatch")
    if version("numpy") != config["numpy_version"] or version("xgboost") != config["xgboost_version"]:
        raise ValueError("financial_model_runtime_mismatch")


def _native_contract(descriptor):
    """B179 is one frozen research artifact, not another model-selection path."""
    if (
        descriptor.get("version") != financial_prefix.SCHEMA
        or descriptor.get("feature_schema") != financial_prefix.SCHEMA
    ):
        raise ValueError("invalid_financial_feature_schema")
    if descriptor.get("feature_dtype") != "float64" or descriptor.get("missing") != "nan":
        raise ValueError("invalid_financial_feature_dtype")
    if descriptor.get("source_sha256") != financial_prefix.source_hashes():
        raise ValueError("financial_projector_source_mismatch")
    if descriptor.get("model_sha256") != B0_SHA256 or descriptor.get("model_bytes") != B0_BYTES:
        raise ValueError("financial_B0_artifact_required")
    if (
        descriptor.get("quality_status") != "quality_target_not_met"
        or descriptor.get("native_support_status") != "not_measured"
    ):
        raise ValueError("invalid_financial_quality_status")
    if descriptor.get("policy") != dict(mode="ml", strength=1, reaction="verify", threshold=B0_THRESHOLD):
        raise ValueError("financial_B0_policy_required")
    _native_runtime(descriptor)
    protocol = descriptor.get("protocol_sha256")
    if not isinstance(protocol, str) or len(protocol) != 64 or any(c not in "0123456789abcdef" for c in protocol):
        raise ValueError("financial_protocol_hash_required")


def deployment_policy():
    configured = settings.SAFEFLOW_FINANCIAL_DEPLOYMENT
    if not configured:
        return dict(
            mode="rules",
            strength=1,
            reaction="verify",
            enable_cash=True,
            quality_status="quality_not_evaluated",
            projector_hash=source_hash(),
        )
    try:
        path = Path(configured)
        if not path.is_absolute():
            path = Path(settings.BASE_DIR) / path
        raw = path.read_bytes()
        descriptor = json.loads(raw)
    except (OSError, ValueError, TypeError) as error:
        raise ValueError("financial_deployment_unavailable") from error
    if not isinstance(descriptor, dict) or descriptor.get("research_only") is not True:
        raise ValueError("financial_research_descriptor_required")
    schema = descriptor.get("feature_schema", "financial-events.v1")
    if schema not in ("financial-events.v1", financial_prefix.SCHEMA):
        raise ValueError("invalid_financial_feature_schema")
    native = schema == financial_prefix.SCHEMA
    projector_hash = financial_prefix.source_hash() if native else source_hash()
    if descriptor.get("projector_sha256") != projector_hash:
        raise ValueError("financial_projector_source_mismatch")
    if native:
        _native_contract(descriptor)
    config = descriptor.get("policy", {})
    if not isinstance(config, dict) or config.get("mode") not in ("rules", "ml", "hybrid"):
        raise ValueError("invalid_financial_deployment_policy")
    if config.get("reaction") not in ("verify", "hold") or type(config.get("strength")) not in (int, float):
        raise ValueError("invalid_financial_deployment_policy")
    quality = descriptor.get("quality_status")
    if quality not in ("quality_not_evaluated", "quality_target_not_met", "development_passed", "quality_target_met"):
        raise ValueError("invalid_financial_quality_status")
    result = {
        **config,
        "enable_cash": True,
        "quality_status": quality,
        "projector_hash": projector_hash,
        "deployment_hash": sha256(raw).hexdigest(),
        "protocol_hash": descriptor.get("protocol_sha256"),
        "research_only": True,
    }
    if native:
        result.update(
            feature_schema=schema, native_support_status="not_measured", source_sha256=descriptor["source_sha256"]
        )
        result.update(numpy_version=descriptor["numpy_version"], xgboost_version=descriptor["xgboost_version"])
    if config["mode"] != "rules":
        require_private_compute()
        names = descriptor.get("feature_names")
        # The selected native model was trained on this complete positional
        # schema. Membership alone cannot bind column meaning to tree inputs.
        if not isinstance(names, list) or names != list(PREFIX_FEATURE_NAMES if native else FEATURE_NAMES):
            raise ValueError("invalid_financial_feature_order")
        threshold = config.get("threshold")
        if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
            raise ValueError("invalid_financial_threshold")
        model_value = descriptor.get("model_file") or descriptor.get("model_path")
        if not isinstance(model_value, str) or not model_value:
            raise ValueError("financial_model_unavailable")
        model = Path(model_value)
        if not model.is_absolute():
            model = path.parent / model
        try:
            relative = model.resolve().relative_to(Path(settings.BASE_DIR).resolve()).as_posix()
        except ValueError as error:
            raise ValueError("financial_model_outside_workspace") from error
        if descriptor.get("model_format") != "xgboost_ubj":
            raise ValueError("financial_native_model_required")
        result["artifact"] = dict(
            path=relative,
            sha256=descriptor.get("model_sha256"),
            feature_names=names,
            xgboost_version=descriptor.get("xgboost_version"),
        )
        raw = _model_bytes(result["artifact"])
        if native and len(raw) != B0_BYTES:
            raise ValueError("financial_B0_artifact_required")
    return result


def _model_bytes(artifact):
    try:
        path = (Path(settings.BASE_DIR) / artifact["path"]).resolve()
        path.relative_to(Path(settings.BASE_DIR).resolve())
        raw = path.read_bytes()
    except (OSError, KeyError, ValueError) as error:
        raise ValueError("financial_model_unavailable") from error
    if sha256(raw).hexdigest() != artifact.get("sha256"):
        raise ValueError("financial_model_hash_mismatch")
    return raw


@lru_cache(maxsize=4)
def _load_model(raw, version):
    require_private_compute()
    try:
        import xgboost
    except ImportError as error:
        raise ValueError("financial_model_unavailable") from error
    if xgboost.__version__ != version:
        raise ValueError("financial_model_runtime_mismatch")
    try:
        model = xgboost.XGBClassifier(n_jobs=1)
        model.load_model(bytearray(raw))
        model.set_params(n_jobs=1)
        return model
    except xgboost.core.XGBoostError as error:
        raise ValueError("financial_model_unavailable") from error


def _validated_model(config):
    require_private_compute()
    artifact = config.get("artifact")
    if not isinstance(artifact, dict):
        raise ValueError("financial_model_deployment_required")
    return _load_model(_model_bytes(artifact), artifact.get("xgboost_version"))


def model_score(features, config):
    require_private_compute()
    import numpy as np

    if not isinstance(config.get("artifact"), dict):
        raise ValueError("financial_model_deployment_required")
    if config.get("feature_schema") == financial_prefix.SCHEMA:
        _native_runtime(config)
        if (
            config.get("source_sha256") != financial_prefix.source_hashes()
            or config.get("projector_hash") != financial_prefix.source_hash()
        ):
            raise ValueError("financial_projector_source_mismatch")
        if config.get("artifact", {}).get("feature_names") != list(PREFIX_FEATURE_NAMES) or set(features) != set(
            PREFIX_FEATURE_NAMES
        ):
            raise ValueError("invalid_financial_feature_order")
        if config["artifact"].get("sha256") != B0_SHA256 or config.get("threshold") != B0_THRESHOLD:
            raise ValueError("financial_B0_artifact_required")
    names = config["artifact"]["feature_names"]
    if any(name not in features for name in names):
        raise ValueError("financial_model_feature_missing")
    matrix = np.array([[np.nan if features[name] is None else features[name] for name in names]], dtype=np.float64)
    if np.isinf(matrix).any():
        raise ValueError("financial_model_feature_invalid")
    model = _validated_model(config)
    if config.get("feature_schema") == financial_prefix.SCHEMA and model.get_booster().num_features() != 179:
        raise ValueError("invalid_financial_feature_order")
    score = float(model.predict_proba(matrix)[0, 1])
    if not math.isfinite(score) or not 0 <= score <= 1:
        raise ValueError("financial_model_score_invalid")
    return score
