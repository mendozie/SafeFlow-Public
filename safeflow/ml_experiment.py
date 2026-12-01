"""Reproducible local model comparisons; no banking activation."""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import psutil
from pydantic import BaseModel, ConfigDict, Field
from sklearn.metrics import brier_score_loss
from threadpoolctl import threadpool_limits

from safeflow.evaluation import classification_metrics
from safeflow.experiment import ExperimentConfig, digest, run, runtime_context, verify_run, write_json, write_jsonl
from safeflow.features import FEATURE_NAMES

CANDIDATES = ("logistic", "random_forest", "hybrid")


def verify_models(output):
    """Reload this project's trusted local artifacts and recompute their outputs."""
    from safeflow.modeling import choose_threshold, load_artifact, predict_scores

    status = load_json(output / "status.json")
    if status["status"] != "succeeded":
        raise ValueError("incomplete experiment")
    if digest(output / "manifest.json") != status["manifest_sha256"]:
        raise ValueError("manifest checksum mismatch")
    manifest = load_json(output / "manifest.json")
    if manifest["experiment_version"] != "models-experiment.v1":
        raise ValueError("unsupported experiment version")
    for name, expected in manifest["hashes"].items():
        path = (output / name).resolve()
        if not path.is_relative_to(output.resolve()) or digest(path) != expected:
            raise ValueError(f"checksum mismatch: {name}")
    if load_json(output / "environment.json") != runtime_context():
        raise ValueError("runtime or code version mismatch")
    verify_run(output / "dataset")
    events = load_rows(output / "dataset/events.jsonl")
    truth = load_rows(output / "dataset/truth.jsonl")
    features = load_rows(output / "dataset/features.jsonl")
    rule_outputs = load_rows(output / "dataset/decisions.jsonl")
    split = load_json(output / "dataset/split.json")
    result = load_json(output / "result.json")
    settings = ModelExperimentConfig.model_validate(load_json(output / "config.json"))
    index = {e["event_id"]: i for i, e in enumerate(events)}
    test = [index[eid] for eid in split["parts"]["test"]]
    validation = [index[eid] for eid in split["parts"]["validation"] if truth[index[eid]]["observed_label"] is not None]
    labels = [truth[i]["observed_label"] for i in validation]
    maximum_difference = 0.0
    validation_ap = {}
    with threadpool_limits(limits=1):
        for name in CANDIDATES:
            rows = [{key: row[key] for key in FEATURE_NAMES} for row in features]
            if name == "hybrid":
                rows = [{**row, "rule_score": rule["score"]} for row, rule in zip(rows, rule_outputs, strict=True)]
            model = load_artifact(output / "artifacts" / name)
            scores = predict_scores(model, rows)
            saved = load_rows(output / f"{name}-predictions.jsonl")
            if [r["event_id"] for r in saved] != [e["event_id"] for e in events]:
                raise ValueError("prediction event alignment mismatch")
            difference = float(np.max(np.abs(np.asarray(scores) - [r["score"] for r in saved])))
            maximum_difference = max(maximum_difference, difference)
            if difference > 1e-12:
                raise ValueError("reloaded predictions differ")
            choice = choose_threshold(labels, [scores[i] for i in validation], max_fpr=settings.validation_fpr_budget)
            threshold = choice["threshold"]
            recomputed_validation = {key: value for key, value in choice.items() if key != "threshold"}
            if recomputed_validation != result["models"][name]["validation_metrics"]:
                raise ValueError("validation metrics differ")
            validation_ap[name] = recomputed_validation["average_precision"]
            artifact = load_json(output / "artifacts" / name / "manifest.json")
            if artifact["metadata"].get("threshold") != threshold:
                raise ValueError("artifact threshold differs")
            if (
                artifact["metadata"].get("rules") != settings.experiment.rules.model_dump(mode="json")
                or artifact["metadata"].get("timezone_offset_minutes")
                != settings.experiment.generator.timezone_offset_minutes
            ):
                raise ValueError("artifact feature context differs")
            if (
                choice != result["models"][name]["threshold_selection"]
                or threshold != result["models"][name]["threshold"]
            ):
                raise ValueError("validation threshold differs")
            outputs = decisions(scores, threshold)
            if [d["flagged"] for d in outputs] != [d["flagged"] for d in saved]:
                raise ValueError("reloaded flags differ")
            metrics = classification_metrics([truth[i]["is_fraud"] for i in test], [outputs[i] for i in test])
            if metrics != result["models"][name]["test_metrics"]:
                raise ValueError("recomputed metrics differ")
    selected = max(CANDIDATES, key=lambda name: (validation_ap[name], -CANDIDATES.index(name)))
    if result["selected_model"] != selected or result["activated"] is not False:
        raise ValueError("selection or activation mismatch")
    selection = load_json(output / "selection.json")
    if selection != {
        "selected_model": selected,
        "basis": "validation observed_label AP; tie logistic, random_forest, hybrid",
        "activated": False,
    }:
        raise ValueError("saved selection differs")
    return {
        "verified": True,
        "models": list(CANDIDATES),
        "max_score_difference": maximum_difference,
        "activated": False,
    }


class ModelExperimentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    experiment: ExperimentConfig = Field(default_factory=ExperimentConfig)
    validation_fpr_budget: float = Field(default=0.05, ge=0, le=1, allow_inf_nan=False)


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def decisions(scores, threshold):
    return [{"score": float(score), "flagged": bool(score >= threshold)} for score in scores]


def reliability(labels, scores):
    bins = []
    for i in range(10):
        selected = [j for j, score in enumerate(scores) if i / 10 <= score < (i + 1) / 10 or i == 9 and score == 1]
        bins.append(
            {
                "lower": i / 10,
                "upper": (i + 1) / 10,
                "count": len(selected),
                "mean_score": float(np.mean([scores[j] for j in selected])) if selected else None,
                "fraud_rate": float(np.mean([labels[j] for j in selected])) if selected else None,
            }
        )
    return bins


def run_models(output: Path, config: dict):
    from safeflow.model_report import render_model_report
    from safeflow.modeling import choose_threshold, fit_candidate, predict_scores, save_artifact

    output.mkdir(parents=True, exist_ok=False)
    stage = "configuration"
    started = time.perf_counter()
    owner = {"pid": psutil.Process().pid, "process_started_at": psutil.Process().create_time()}

    def status(next_stage):
        nonlocal stage
        stage = next_stage
        write_json(output / "status.json", {"status": "running", "stage": stage, **owner})

    try:
        write_json(output / "requested-config.json", config)
        write_json(output / "environment.json", runtime_context())
        settings = ModelExperimentConfig.model_validate(config)
        resolved = settings.model_dump(mode="json")
        write_json(output / "config.json", resolved)
        status("dataset")
        baseline = run(output / "dataset", resolved["experiment"])
        events = load_rows(output / "dataset/events.jsonl")
        truth = load_rows(output / "dataset/truth.jsonl")
        features = load_rows(output / "dataset/features.jsonl")
        rule_outputs = load_rows(output / "dataset/decisions.jsonl")
        rows = [
            {**{key: row[key] for key in FEATURE_NAMES}, "rule_score": rule["score"]}
            for row, rule in zip(features, rule_outputs, strict=True)
        ]
        split = load_json(output / "dataset/split.json")
        index = {event["event_id"]: i for i, event in enumerate(events)}
        parts = {name: [index[eid] for eid in ids] for name, ids in split["parts"].items()}
        known = {
            name: [i for i in parts[name] if truth[i]["observed_label"] is not None] for name in ("train", "validation")
        }
        for name, indices in known.items():
            if {truth[i]["observed_label"] for i in indices} != {False, True}:
                raise ValueError(f"both observed classes required in {name}")
        write_json(
            output / "training.json",
            {
                **{f"{name}_ids": [events[i]["event_id"] for i in indices] for name, indices in known.items()},
                "labels": "observed_label",
                "history": "all preceding observed events; no labels",
                "excluded_unknown_labels": {name: len(parts[name]) - len(indices) for name, indices in known.items()},
            },
        )
        train_labels = [truth[i]["observed_label"] for i in known["train"]]
        val_labels = [truth[i]["observed_label"] for i in known["validation"]]
        test_labels = [truth[i]["is_fraud"] for i in parts["test"]]
        models = {}
        all_outputs = {}
        status("training_and_validation")
        with threadpool_limits(limits=1):
            for name in CANDIDATES:
                candidate_rows = (
                    rows if name == "hybrid" else [{key: row[key] for key in FEATURE_NAMES} for row in rows]
                )
                model = fit_candidate(
                    name,
                    [candidate_rows[i] for i in known["train"]],
                    train_labels,
                    seed=settings.experiment.generator.seed,
                )
                scores = predict_scores(model, candidate_rows)
                validation_scores = [scores[i] for i in known["validation"]]
                choice = choose_threshold(val_labels, validation_scores, max_fpr=settings.validation_fpr_budget)
                threshold = choice["threshold"]
                model_decisions = decisions(scores, threshold)
                all_outputs[name] = model_decisions
                models[name] = {
                    "threshold": threshold,
                    "validation_metrics": classification_metrics(
                        val_labels, [model_decisions[i] for i in known["validation"]]
                    ),
                    "threshold_selection": choice,
                }
                save_artifact(
                    model,
                    output / "artifacts" / name,
                    metadata={
                        "threshold": threshold,
                        "rules": resolved["experiment"]["rules"],
                        "timezone_offset_minutes": settings.experiment.generator.timezone_offset_minutes,
                        "generator": resolved["experiment"]["generator"],
                        "events_sha256": digest(output / "dataset/events.jsonl"),
                        "training_provenance_sha256": digest(output / "training.json"),
                    },
                )
        selected = max(
            CANDIDATES,
            key=lambda name: (models[name]["validation_metrics"]["average_precision"], -CANDIDATES.index(name)),
        )
        write_json(
            output / "selection.json",
            {
                "selected_model": selected,
                "basis": "validation observed_label AP; tie logistic, random_forest, hybrid",
                "activated": False,
            },
        )
        status("test_evaluation")
        models["rules"] = {
            "threshold": 1,
            "validation_metrics": classification_metrics(val_labels, [rule_outputs[i] for i in known["validation"]]),
        }
        all_outputs["rules"] = rule_outputs
        world = load_json(output / "dataset/world.json")
        accounts = {a["account_id"]: a["client_id"] for a in world["accounts"]}
        profiles = {c["client_id"]: c["profile"] for c in world["clients"]}
        for name, candidate in models.items():
            outputs = all_outputs[name]
            candidate["test_metrics"] = classification_metrics(test_labels, [outputs[i] for i in parts["test"]])
            groups = {}
            for i in parts["test"]:
                labels = [
                    f"scenario:{truth[i]['scenario']}",
                    f"profile:{profiles[accounts[events[i]['source_account_id']]]}",
                ]
                if truth[i]["legitimate_kind"]:
                    labels.append(f"legitimate:{truth[i]['legitimate_kind']}")
                for label in labels:
                    groups.setdefault(label, []).append(i)
            candidate["groups"] = {
                label: classification_metrics([truth[i]["is_fraud"] for i in ids], [outputs[i] for i in ids])
                for label, ids in groups.items()
            }
            errors = [
                dict(
                    event_id=events[i]["event_id"],
                    error="FN" if truth[i]["is_fraud"] else "FP",
                    occurred_at=events[i]["occurred_at"],
                    amount_minor=events[i]["money"]["amount_minor"],
                    scenario=truth[i]["scenario"],
                    legitimate_kind=truth[i]["legitimate_kind"],
                    features=rows[i],
                    decision=outputs[i],
                )
                for i in parts["test"]
                if truth[i]["is_fraud"] != outputs[i]["flagged"]
            ]
            write_jsonl(output / f"{name}-errors.jsonl", errors)
            write_jsonl(
                output / f"{name}-predictions.jsonl",
                [{**d, "event_id": e["event_id"]} for e, d in zip(events, outputs, strict=True)],
            )
            candidate["errors"] = errors[:100]
            candidate["error_count"] = len(errors)
            if name != "rules":
                test_scores = [outputs[i]["score"] for i in parts["test"]]
                candidate["brier_score"] = float(brier_score_loss(test_labels, test_scores))
                candidate["reliability"] = reliability(test_labels, test_scores)
        result = {
            "status": "succeeded",
            "rows": len(events),
            "split_sizes": baseline["split_sizes"],
            "models": models,
            "selected_model": selected,
            "activated": False,
            "config": resolved,
            "validation_fpr_budget": settings.validation_fpr_budget,
            "selection_note": "Выбор по AP на validation с доступными метками; test не участвует. При равенстве: logistic, random_forest, hybrid.",
            "limitations": baseline["limitations"]
            + [
                f"Бюджет FPR {settings.validation_fpr_budget:.1%} относится к validation и не гарантирует такой же результат на test.",
                "Predict_proba проверены по Brier и группам надёжности; калиброванность не утверждается.",
                "Обучение и выбор порога используют доступные observed_label; итоговая оценка использует чистый эталон.",
                "Модель не активирована в банке.",
            ],
            "resources": {
                "elapsed_before_report_seconds": time.perf_counter() - started,
                "rss_bytes_at_evaluation_end": psutil.Process().memory_info().rss,
                "boundary": "local experiment process; RSS not peak; no bank HTTP/DB",
            },
            "files": {
                "Конфигурация": "config.json",
                "Результаты": "result.json",
                "Выбор модели": "selection.json",
                "Обучающие строки": "training.json",
                "Разбиение": "dataset/split.json",
                **{f"Ошибки {name}": f"{name}-errors.jsonl" for name in models},
            },
        }
        status("report")
        write_json(output / "result.json", result)
        (output / "report.html").write_text(render_model_report(result), encoding="utf-8")
        hashes = {
            p.relative_to(output).as_posix(): digest(p)
            for p in sorted(output.rglob("*"))
            if p.is_file() and p != output / "status.json"
        }
        write_json(output / "manifest.json", {"experiment_version": "models-experiment.v1", "hashes": hashes})
        write_json(
            output / "status.json",
            {"status": "succeeded", "stage": "complete", "manifest_sha256": digest(output / "manifest.json")},
        )
        return result
    except BaseException as exc:
        write_json(
            output / "status.json",
            {
                "status": "interrupted" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "failed",
                "stage": stage,
                "error_type": type(exc).__name__,
                "message": str(exc),
            },
        )
        raise


def main():
    parser = argparse.ArgumentParser(description="SafeFlow local ML comparison")
    commands = parser.add_subparsers(dest="command", required=True)
    runner = commands.add_parser("run")
    runner.add_argument("--config", required=True)
    runner.add_argument("--output", required=True)
    verifier = commands.add_parser("verify")
    verifier.add_argument("--run-dir", required=True)
    args = parser.parse_args()
    try:
        if args.command == "run":
            raw = None
            try:
                raw = Path(args.config).read_text(encoding="utf-8-sig")
                config = json.loads(raw)
            except (ValueError, OSError) as exc:
                folder = Path(args.output)
                folder.mkdir(parents=True, exist_ok=False)
                write_json(folder / "environment.json", runtime_context())
                if raw is not None:
                    (folder / "requested-config.txt").write_text(raw, encoding="utf-8")
                write_json(
                    folder / "status.json",
                    {
                        "status": "failed",
                        "stage": "configuration_read",
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                    },
                )
                raise
            result = run_models(Path(args.output), config)
            result = {
                "status": result["status"],
                "selected_model": result["selected_model"],
                "models": {name: item["test_metrics"] for name, item in result["models"].items()},
                "activated": False,
            }
        else:
            result = verify_models(Path(args.run_dir))
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
        return 0
    except (ValueError, OSError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=True), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
