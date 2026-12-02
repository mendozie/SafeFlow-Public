"""Pinned local Pipelines for a synthetic stand, independent of payment policy.

Only server-owned registry entries can authorize deserialization. An artifact ID
is a manifest SHA, never a client-supplied path. History is rebuilt per request.
"""

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from bank.release_policy import get_release_policy, require_private_compute
from safeflow.features import FEATURE_VERSION, feature_rows

ROOT = Path(__file__).resolve().parents[1]
QUALITY_STATUS = "target_not_met"


def load_artifact(manifest, pipeline_bytes, *, python_patch_upgrade=None):
    require_private_compute()
    from safeflow.modeling import load_artifact_snapshot

    return load_artifact_snapshot(manifest, pipeline_bytes, python_patch_upgrade=python_patch_upgrade)


def predict_scores(model, rows):
    require_private_compute()
    from safeflow.modeling import predict_scores as predict

    return predict(model, rows)


@dataclass(frozen=True)
class TrustedArtifact:
    artifact_id: str
    run_directory: Path
    candidate: str
    hashes: Mapping[str, str]


def _metadata_json(base, name, expected):
    base = Path(base).resolve()
    path = (base / name).resolve()
    if (
        not path.is_relative_to(base)
        or path.suffix != ".json"
        or not isinstance(expected, str)
        or len(expected) != 64
    ):
        raise ValueError("invalid_metadata_registry")
    raw = path.read_bytes()
    if len(raw) > 1024 * 1024 or hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("metadata_checksum_differs")
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("invalid_saved_metadata")
    return value


def _saved_metadata(entry):
    result = {
        "artifact_id": entry.artifact_id,
        "candidate": entry.candidate,
        "model_status": "saved_metadata_unavailable",
        "model_score": None,
        "model_flagged": False,
        "activation_allowed": False,
        "threshold": None,
        "feasible": None,
        "quality_status": QUALITY_STATUS,
        "validation_scope": "synthetic_only",
        "features_version": None,
        "reload_verified": False,
        "saved_metadata_verified": False,
        "feasibility_basis": None,
    }
    try:
        name = f"artifacts/{entry.candidate}/manifest.json"
        if entry.artifact_id != entry.hashes[name]:
            raise ValueError("metadata_identity_differs")
        manifest = _metadata_json(entry.run_directory, name, entry.hashes[name])
        saved = _metadata_json(entry.run_directory, "result.json", entry.hashes["result.json"])["models"][entry.candidate]
        threshold = saved["threshold"]
        if (
            manifest.get("candidate") != entry.candidate
            or type(threshold) not in (int, float)
            or not math.isfinite(threshold)
            or not 0 <= threshold <= math.nextafter(1.0, math.inf)
            or threshold != manifest["metadata"]["threshold"]
        ):
            raise ValueError("invalid_saved_threshold")
        feasible = saved.get("threshold_selection", {}).get("feasible")
        no_positive = saved["validation_metrics"]["no_positive_predictions"]
        features_version = manifest.get("feature_version")
        if features_version is not None and type(features_version) is not str:
            raise ValueError("invalid_saved_feature_version")
        if type(no_positive) is not bool or (feasible is not None and type(feasible) is not bool):
            raise ValueError("invalid_saved_feasibility")
        result.update(
            model_status="saved",
            saved_metadata_verified=True,
            threshold=threshold,
            feasible=feasible,
            feasibility_basis="saved_selection" if feasible is not None else "not_recorded_in_result",
            features_version=features_version,
        )
    except (OSError, ValueError, TypeError, KeyError):
        result["error_code"] = "saved_metadata_unavailable"
    return result


def _native_saved_metadata(root, configured):
    if type(configured) not in (tuple, list):
        raise ValueError("invalid_saved_descriptor_registry")
    result = []
    for entry in configured:
        if type(entry) is not dict or set(entry) != {"path", "sha256"} or type(entry["path"]) is not str:
            raise ValueError("invalid_saved_descriptor_registry")
        if Path(entry["path"]).is_absolute() or ".." in Path(entry["path"]).parts:
            raise ValueError("invalid_saved_descriptor_registry")
        descriptor = _metadata_json(root, entry["path"], entry["sha256"])
        threshold = descriptor.get("policy", {}).get("threshold")
        feasible = descriptor.get("threshold_selection", {}).get("feasible")
        artifact_id = descriptor.get("model_sha256")
        if (
            type(artifact_id) is not str
            or len(artifact_id) != 64
            or type(threshold) not in (int, float)
            or not math.isfinite(threshold)
            or not 0 <= threshold <= 1
            or (feasible is not None and type(feasible) is not bool)
        ):
            raise ValueError("invalid_saved_descriptor")
        result.append({
            "artifact_id": artifact_id,
            "candidate": descriptor.get("version"),
            "model_status": "saved",
            "model_score": None,
            "model_flagged": False,
            "activation_allowed": False,
            "reload_verified": False,
            "saved_metadata_verified": True,
            "threshold": threshold,
            "feasible": feasible,
            "feasibility_basis": "saved_selection" if feasible is not None else "not_recorded_in_descriptor",
            "features_version": descriptor.get("feature_schema"),
            "quality_status": descriptor.get("quality_status"),
            "native_support_status": descriptor.get("native_support_status"),
            "validation_scope": "saved_descriptor_only",
            "descriptor_sha256": entry["sha256"],
        })
    return result


def _load_checked(entry):
    require_private_compute()
    candidate = entry.candidate
    if candidate not in ("logistic", "random_forest"):
        raise ValueError("unsupported input contract")
    names = {
        f"artifacts/{candidate}/manifest.json",
        f"artifacts/{candidate}/pipeline.joblib",
        "dataset/features.jsonl",
        f"{candidate}-predictions.jsonl",
        "result.json",
    }
    if set(entry.hashes) != names or entry.artifact_id != entry.hashes[f"artifacts/{candidate}/manifest.json"]:
        raise ValueError("incomplete trusted registry entry")
    contents = {}
    base = entry.run_directory.resolve()
    for name, expected in entry.hashes.items():
        path = (base / name).resolve()
        if not path.is_relative_to(base):
            raise ValueError("artifact escapes registry root")
        contents[name] = path.read_bytes()
        if hashlib.sha256(contents[name]).hexdigest() != expected:
            raise ValueError("pinned artifact checksum differs")
    manifest = json.loads(contents[f"artifacts/{candidate}/manifest.json"])
    if manifest.get("candidate") != candidate:
        raise ValueError("registry candidate differs from manifest")
    saved = json.loads(contents["result.json"])["models"][candidate]
    threshold = saved["threshold"]
    if (
        type(threshold) not in (int, float)
        or not math.isfinite(threshold)
        or not 0 <= threshold <= math.nextafter(1.0, math.inf)
        or threshold != manifest["metadata"]["threshold"]
    ):
        raise ValueError("frozen operating point mismatch")
    # Older model.v2 manifests predate an explicit feasible field. A validation
    # result with no alerts is conservatively disabled on all future scores.
    explicit = saved.get("threshold_selection", {}).get("feasible")
    no_positive = saved["validation_metrics"]["no_positive_predictions"]
    if type(no_positive) is not bool or (explicit is not None and type(explicit) is not bool):
        raise ValueError("invalid operating point status")
    feasible = explicit if explicit is not None else not no_positive
    basis = "saved_selection" if explicit is not None else "legacy_validation_no_positive_guard"
    controls = [json.loads(line) for line in contents["dataset/features.jsonl"].splitlines()]
    scores = [json.loads(line) for line in contents[f"{candidate}-predictions.jsonl"].splitlines()]
    if not controls or len(controls) != len(scores):
        raise ValueError("nonempty aligned reload controls required")
    ids = [row["event_id"] for row in controls]
    if len(set(ids)) != len(ids) or ids != [row["event_id"] for row in scores]:
        raise ValueError("reload control event alignment differs")
    rows = [{k: v for k, v in row.items() if k != "event_id"} for row in controls]
    # Existing loader checks version, exact schema, packages, pipeline hash,
    # fitted preprocessing and parameters before the artifact can be used.
    qualified = entry.artifact_id == DEFAULT_ARTIFACT_ID and entry.hashes == _DEFAULT_HASHES
    model = load_artifact(
        manifest,
        contents[f"artifacts/{candidate}/pipeline.joblib"],
        python_patch_upgrade=("3.14.7", "3.14.10") if qualified else None,
    )
    restored = predict_scores(model, rows)
    if any(
        type(row["score"]) not in (int, float)
        or not math.isfinite(row["score"])
        or not 0 <= row["score"] <= 1
        or not math.isfinite(actual)
        or not 0 <= actual <= 1
        or abs(actual - row["score"]) > 1e-12
        or (actual >= threshold) != (row["score"] >= threshold)
        for actual, row in zip(restored, scores, strict=True)
    ):
        raise ValueError("saved control score parity failed")
    return model, threshold, feasible, basis


class DetectorRegistry:
    """Server-owned dependency, also allowing isolated trusted fixtures in tests."""

    def __init__(self, entries):
        entries = list(entries)
        self.entries = {entry.artifact_id: entry for entry in entries}
        if len(self.entries) != len(entries):
            raise ValueError("duplicate artifact ID")

    def _resolve(self, artifact_id):
        result = {
            "artifact_id": artifact_id,
            "model_status": "not_active" if artifact_id is None else "unavailable",
            "model_score": None,
            "model_flagged": False,
            "activation_allowed": False,
            "threshold": None,
            "feasible": False,
            "quality_status": QUALITY_STATUS,
            "validation_scope": "synthetic_only",
            "features_version": FEATURE_VERSION,
            "reload_verified": False,
            "feasibility_basis": None,
        }
        if artifact_id is None:
            return result, None
        entry = self.entries.get(artifact_id) if isinstance(artifact_id, str) else None
        if entry is None:
            result["error_code"] = "unknown_artifact"
            return result, None
        try:
            model, threshold, feasible, basis = _load_checked(entry)
        except Exception:
            # Never leak local paths or deserialize a fallback after failure.
            result["error_code"] = "artifact_validation_failed"
            return result, None
        result.update(
            model_status="ready",
            activation_allowed=True,
            threshold=threshold,
            feasible=feasible,
            reload_verified=True,
            feasibility_basis=basis,
            candidate=entry.candidate,
        )
        return result, model

    def available_models(self):
        require_private_compute()
        return [self._resolve(artifact_id)[0] for artifact_id in self.entries]

    def metadata_models(self):
        return [_saved_metadata(entry) for entry in self.entries.values()]

    def evaluate(self, events, artifact_id=None):
        if artifact_id is not None or get_release_policy().mode == "saved_read":
            require_private_compute()
        rows = feature_rows(events)
        if not rows:
            raise ValueError("current event and its causal history required")
        result, model = self._resolve(artifact_id)
        result["features"] = rows[-1]
        if model is not None:
            try:
                score = predict_scores(model, [rows[-1]])[0]
                if not math.isfinite(score) or not 0 <= score <= 1:
                    raise ValueError("invalid model score")
            except Exception:
                result.update(model_status="unavailable", activation_allowed=False, error_code="model_inference_failed")
            else:
                result.update(
                    model_score=score, model_flagged=bool(result["feasible"] and score >= result["threshold"])
                )
        return result


# Chosen for the existing 12-public-feature input contract and full fitted
# preprocessing, not test quality or the research-selected winner. No H3 model.
DEFAULT_ARTIFACT_ID = "705b95b9e897a301b84e055345924ab9a3c40afe9c8b14c2fdb81732a1e8066c"
LEGACY_RUN_DIRECTORY = ROOT / ".local" / "legacy-logistic"
_DEFAULT_HASHES = MappingProxyType(
    {
        "artifacts/logistic/manifest.json": "705b95b9e897a301b84e055345924ab9a3c40afe9c8b14c2fdb81732a1e8066c",
        "artifacts/logistic/pipeline.joblib": "fd5516057097912637dfa74b984f3bdd9c832d30a7511cd24ed62595c4d3d42a",
        "dataset/features.jsonl": "5fe0944bc0007cd0dd149e9c3ec0fd00079d0652d76b14988e1777be689b9c2c",
        "logistic-predictions.jsonl": "362cac023e298ee0d7f27c04fe9fd99d45543ea643abd7f56c76fd4ff6367705",
        "result.json": "1de4683c074e64308c10552a3a2412630b6c3250ceb81341fbfc125eb0728b57",
    }
)
_REGISTRY = DetectorRegistry(
    [
        TrustedArtifact(
            DEFAULT_ARTIFACT_ID,
            LEGACY_RUN_DIRECTORY,
            "logistic",
            _DEFAULT_HASHES,
        )
    ]
)


def available_models():
    return _REGISTRY.available_models()


def metadata_models():
    from django.conf import settings
    from django.core.exceptions import ImproperlyConfigured

    try:
        native = _native_saved_metadata(settings.BASE_DIR, getattr(settings, "SAFEFLOW_SAVED_MODEL_DESCRIPTORS", ()))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ImproperlyConfigured("saved_descriptor_registry_unavailable") from exc
    return _REGISTRY.metadata_models() + native


def evaluate(events, artifact_id=None):
    return _REGISTRY.evaluate(events, artifact_id)
