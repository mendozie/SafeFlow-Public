"""Public detector boundary tests use a tiny local fixture, never research training."""

import hashlib
import json
import math
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from bank.detector import LEGACY_RUN_DIRECTORY, DetectorRegistry, TrustedArtifact
from safeflow.contracts import Money, ObservedEvent
from safeflow.features import FEATURE_NAMES, feature_rows
from safeflow.modeling import fit_candidate, predict_scores, save_artifact


def event(seq, *, stream=1, amount=10000):
    return ObservedEvent(
        stream_id=UUID(int=stream),
        event_id=UUID(int=seq + 10),
        event_seq=seq,
        occurred_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=seq),
        source_account_id=UUID(int=2),
        target_account_id=UUID(int=3),
        money=Money(amount_minor=str(amount)),
        recipient_new=None,
        device_changed=None,
    )


def write_lines(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


@pytest.fixture
def artifact(tmp_path):
    events = [event(i + 1, amount=100 * (i + 1)) for i in range(12)]
    rows = feature_rows(events)
    model = fit_candidate("logistic", rows, [0] * 6 + [1] * 6)
    directory = tmp_path / "artifacts" / "logistic"
    save_artifact(model, directory, {"threshold": 0.0})
    (tmp_path / "dataset").mkdir()
    write_lines(
        tmp_path / "dataset" / "features.jsonl", [dict(row, event_id=str(e.event_id)) for row, e in zip(rows, events)]
    )
    scores = predict_scores(model, rows)
    write_lines(
        tmp_path / "logistic-predictions.jsonl",
        [{"event_id": str(e.event_id), "score": s} for e, s in zip(events, scores)],
    )
    (tmp_path / "result.json").write_text(
        json.dumps(
            {"models": {"logistic": {"threshold": 0.0, "validation_metrics": {"no_positive_predictions": True}}}}
        )
    )
    names = [
        "artifacts/logistic/manifest.json",
        "artifacts/logistic/pipeline.joblib",
        "dataset/features.jsonl",
        "logistic-predictions.jsonl",
        "result.json",
    ]
    hashes = {n: hashlib.sha256((tmp_path / n).read_bytes()).hexdigest() for n in names}
    entry = TrustedArtifact(hashes[names[0]], tmp_path, "logistic", hashes)
    return entry, events, model


def test_registry_uses_one_snapshot_of_each_pinned_model_file(artifact, monkeypatch):
    from pathlib import Path

    entry, events, _ = artifact
    pinned = {
        entry.run_directory / "artifacts/logistic/manifest.json",
        entry.run_directory / "artifacts/logistic/pipeline.joblib",
    }
    opened = []
    original_open = Path.open

    def track_open(path, *args, **kwargs):
        if path in pinned:
            opened.append(path)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track_open)
    assert DetectorRegistry([entry]).evaluate(events, entry.artifact_id)["model_status"] == "ready"
    assert sorted(opened) == sorted(pinned)


def test_python_patch_upgrade_requires_the_registered_manifest_controls_and_package_versions(artifact, monkeypatch):
    from bank import detector
    from safeflow import modeling

    entry, _, _ = artifact
    name = "artifacts/logistic/manifest.json"
    path = entry.run_directory / name
    manifest = json.loads(path.read_bytes())
    manifest["package_versions"]["python"] = "3.14.7"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    manifest_id = hashlib.sha256(path.read_bytes()).hexdigest()
    hashes = {**entry.hashes, name: manifest_id}
    fixture = TrustedArtifact(manifest_id, entry.run_directory, entry.candidate, hashes)
    runtime = {**manifest["package_versions"], "python": "3.14.10"}
    monkeypatch.setattr(modeling, "_versions", lambda: runtime)

    def available():
        return DetectorRegistry([fixture]).available_models()[0]["reload_verified"]

    with pytest.raises(ValueError, match="package versions mismatch"):
        modeling.load_artifact(path.parent)
    assert not available()
    monkeypatch.setattr(detector, "DEFAULT_ARTIFACT_ID", manifest_id)
    assert not available()  # Same manifest ID alone does not qualify a different set of controls.
    monkeypatch.setattr(detector, "_DEFAULT_HASHES", hashes)
    assert available()
    runtime["python"] = "3.14.11"
    assert not available()
    runtime["python"] = "3.14.10"
    runtime["joblib"] = "different"
    assert not available()


def test_nonfeasible_never_alerts_even_above_saved_threshold(artifact):
    entry, events, model = artifact
    result = DetectorRegistry([entry]).evaluate(events, entry.artifact_id)
    assert result["model_status"] == "ready"
    assert result["model_score"] == pytest.approx(predict_scores(model, feature_rows(events))[-1], abs=1e-12)
    assert result["model_score"] > result["threshold"]
    assert result["model_flagged"] is False
    assert result["feasible"] is False
    assert result["quality_status"] == "target_not_met"
    assert result["activation_allowed"] is True


@pytest.mark.parametrize("artifact_id", [None, "../../untrusted/pipeline.joblib", "unknown"])
def test_inactive_or_unknown_never_loads_or_invents_score(artifact, artifact_id):
    entry, events, _ = artifact
    result = DetectorRegistry([entry]).evaluate(events, artifact_id)
    assert result["model_status"] == ("not_active" if artifact_id is None else "unavailable")
    assert result["model_score"] is None
    assert result["model_flagged"] is False
    assert result["activation_allowed"] is False
    assert result["features"]["device_unknown"] == 1
    assert result["features"]["recipient_unknown"] == 1


def test_prefix_scores_equal_offline_and_worlds_do_not_share_history(artifact):
    entry, events, model = artifact
    registry = DetectorRegistry([entry])
    offline = predict_scores(model, feature_rows(events))
    for index in (0, 3, 11):
        result = registry.evaluate(events[: index + 1], entry.artifact_id)
        assert result["features"] == feature_rows(events)[index]
        assert result["model_score"] == pytest.approx(offline[index], abs=1e-12)
    # A different stream evaluated between repeat calls cannot contaminate state.
    registry.evaluate([event(1, stream=99)], entry.artifact_id)
    assert registry.evaluate(events[:1], entry.artifact_id)["features"]["count_1d"] == 0
    assert registry.evaluate(events[:1], entry.artifact_id)["model_score"] == pytest.approx(offline[0], abs=1e-12)


@pytest.mark.parametrize(
    "bad_history", [[], [event(1), event(1)], [event(2), event(1)], [event(1), event(2, stream=99)]]
)
def test_invalid_causal_history_is_rejected(artifact, bad_history):
    entry, _, _ = artifact
    with pytest.raises(ValueError):
        DetectorRegistry([entry]).evaluate(bad_history, entry.artifact_id)


def test_hidden_truth_is_not_an_observed_input(artifact):
    entry, events, _ = artifact
    polluted = events[0].model_dump()
    polluted["is_fraud"] = True
    with pytest.raises(ValueError):
        DetectorRegistry([entry]).evaluate([polluted], entry.artifact_id)


@pytest.mark.parametrize(
    "name",
    [
        "artifacts/logistic/manifest.json",
        "artifacts/logistic/pipeline.joblib",
        "dataset/features.jsonl",
        "logistic-predictions.jsonl",
        "result.json",
    ],
)
def test_tampered_pinned_file_is_rejected_before_deserialization(artifact, name, monkeypatch):
    entry, events, _ = artifact
    path = entry.run_directory / name
    path.write_bytes(path.read_bytes() + b" ")

    def forbidden(*args, **kwargs):
        pytest.fail("deserialized before checking pinned trust boundary")

    monkeypatch.setattr("safeflow.modeling.joblib.load", forbidden)
    result = DetectorRegistry([entry]).evaluate(events, entry.artifact_id)
    assert result["model_status"] == "unavailable"
    assert result["model_score"] is None
    assert result["model_flagged"] is False


def test_even_trusted_controls_must_match_restored_pipeline(artifact):
    entry, events, _ = artifact
    name = "logistic-predictions.jsonl"
    path = entry.run_directory / name
    scores = [json.loads(line) for line in path.read_text().splitlines()]
    scores[0]["score"] = 0.987654
    write_lines(path, scores)
    repinned = TrustedArtifact(
        entry.artifact_id,
        entry.run_directory,
        entry.candidate,
        dict(entry.hashes, **{name: hashlib.sha256(path.read_bytes()).hexdigest()}),
    )
    result = DetectorRegistry([repinned]).evaluate(events, entry.artifact_id)
    assert result["model_status"] == "unavailable"
    assert result["activation_allowed"] is False


def test_score_inside_numeric_tolerance_must_stay_on_same_side_of_threshold(artifact):
    entry, _, _ = artifact
    directory = entry.run_directory
    name = "artifacts/logistic/manifest.json"
    manifest = json.loads((directory / name).read_bytes())
    report = json.loads((directory / "result.json").read_bytes())
    controls = [json.loads(line) for line in (directory / "logistic-predictions.jsonl").read_bytes().splitlines()]
    threshold = controls[0]["score"]
    controls[0]["score"] = math.nextafter(threshold, 0)
    assert 0 < threshold - controls[0]["score"] < 1e-12
    manifest["metadata"]["threshold"] = report["models"]["logistic"]["threshold"] = threshold
    (directory / name).write_text(json.dumps(manifest), encoding="utf-8")
    (directory / "result.json").write_text(json.dumps(report), encoding="utf-8")
    write_lines(directory / "logistic-predictions.jsonl", controls)
    hashes = {path: hashlib.sha256((directory / path).read_bytes()).hexdigest() for path in entry.hashes}
    repinned = TrustedArtifact(hashes[name], directory, "logistic", hashes)
    assert not DetectorRegistry([repinned]).available_models()[0]["reload_verified"]


def test_fixed_registry_public_metadata_and_real_reload():
    from bank.detector import DEFAULT_ARTIFACT_ID, available_models, evaluate

    models = available_models()
    assert len(models) == 1
    assert models[0]["artifact_id"] == DEFAULT_ARTIFACT_ID
    assert not re.search(r"[A-Za-z]:[\\/]", json.dumps(models)) and "pipeline.joblib" not in json.dumps(models)
    if not LEGACY_RUN_DIRECTORY.exists():
        assert models[0]["model_status"] == "unavailable"
        assert models[0]["reload_verified"] is False
        assert models[0]["activation_allowed"] is False
        result = evaluate([event(1)], DEFAULT_ARTIFACT_ID)
        assert result["model_score"] is None and result["model_flagged"] is False
        return
    assert models[0]["reload_verified"] is True
    assert models[0]["feasible"] is False
    assert models[0]["quality_status"] == "target_not_met"
    result = evaluate([event(1)], DEFAULT_ARTIFACT_ID)
    assert result["model_status"] == "ready" and 0 <= result["model_score"] <= 1
    assert set(result["features"]) == set(FEATURE_NAMES)


def test_live_prediction_failure_disables_model_without_fallback(artifact, monkeypatch):
    entry, events, _ = artifact
    original = predict_scores

    def failing_live(model, rows):
        if len(rows) == 1:
            raise ValueError("unavailable runtime")
        return original(model, rows)

    monkeypatch.setattr("bank.detector.predict_scores", failing_live)
    result = DetectorRegistry([entry]).evaluate(events, entry.artifact_id)
    assert result["model_status"] == "unavailable"
    assert result["model_score"] is None and result["model_flagged"] is False
    assert result["activation_allowed"] is False


@pytest.mark.parametrize("use_legacy", [False, True], ids=["synthetic-pipeline", "archived-logistic"])
def test_real_registry_reload_in_fresh_process_matches_current_process(artifact, use_legacy):
    from bank.detector import DEFAULT_ARTIFACT_ID, evaluate

    if use_legacy and not LEGACY_RUN_DIRECTORY.exists():
        pytest.skip("optional archived logistic Pipeline is not installed")
    entry, _, _ = artifact
    events = [event(1), event(2)]
    program = """import json,sys
from pathlib import Path
from bank.detector import DEFAULT_ARTIFACT_ID, DetectorRegistry, TrustedArtifact, evaluate
from safeflow.contracts import ObservedEvent
payload = json.load(sys.stdin)
events = [ObservedEvent.model_validate(x) for x in payload['events']]
if payload['legacy']:
    result = evaluate(events, DEFAULT_ARTIFACT_ID)
else:
    entry = TrustedArtifact(payload['id'], Path(payload['root']), 'logistic', payload['hashes'])
    result = DetectorRegistry([entry]).evaluate(events, entry.artifact_id)
print(json.dumps(result))
"""
    process = subprocess.run(
        [sys.executable, "-B", "-c", program],
        input=json.dumps(
            {
                "events": [e.model_dump(mode="json") for e in events],
                "legacy": use_legacy,
                "id": entry.artifact_id,
                "root": str(entry.run_directory),
                "hashes": entry.hashes,
            }
        ),
        capture_output=True,
        text=True,
        check=True,
        cwd=Path(__file__).resolve().parents[1],
    )
    restored = json.loads(process.stdout)
    current = (
        evaluate(events, DEFAULT_ARTIFACT_ID)
        if use_legacy
        else DetectorRegistry([entry]).evaluate(events, entry.artifact_id)
    )
    assert restored["model_status"] == "ready" and restored["reload_verified"] is True
    assert restored["features"] == current["features"]
    assert restored["model_score"] == pytest.approx(current["model_score"], abs=1e-12)
    assert restored["model_flagged"] is False


def test_nonfinite_reload_output_never_passes_parity(artifact, monkeypatch):
    entry, events, _ = artifact
    monkeypatch.setattr("bank.detector.predict_scores", lambda model, rows: [float("nan")] * len(rows))
    result = DetectorRegistry([entry]).available_models()[0]
    assert result["model_status"] == "unavailable"
    assert result["reload_verified"] is False
