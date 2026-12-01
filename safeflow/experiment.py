"""Local, immutable rule-baseline experiments and saved evidence."""

import hashlib
import importlib.metadata
import json
import platform
import sys
import time
from pathlib import Path

import psutil
from pydantic import BaseModel, ConfigDict, Field

from safeflow.contracts import EVENT_VERSION, ObservedEvent, Truth
from safeflow.evaluation import SplitError, classification_metrics, signal_summary, temporal_split
from safeflow.features import FEATURE_NAMES, FEATURE_VERSION, feature_rows
from safeflow.generator import GeneratorConfig, generate
from safeflow.replay import validate_replay
from safeflow.report import render_report
from safeflow.rules import RULES_VERSION, RuleConfig, evaluate_rules


class ExperimentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    generator: GeneratorConfig = Field(default_factory=GeneratorConfig)
    rules: RuleConfig = Field(default_factory=RuleConfig)


def write_json(path, data):
    content = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    temporary = path.with_suffix(path.suffix + ".writing")
    temporary.write_text(content, encoding="utf-8")
    for attempt in range(5):
        try:
            temporary.replace(path)
            break
        except PermissionError:
            if sys.platform != "win32" or attempt == 4:
                raise
            # A concurrent Windows reader briefly denies delete-sharing.
            # Keep the old complete file until atomic replacement succeeds.
            time.sleep(0.01 * 2**attempt)


def write_jsonl(path, rows):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def runtime_context():
    return {
        "versions": {
            "python": platform.python_version(),
            **{
                name: importlib.metadata.version(name)
                for name in (
                    "numpy",
                    "scipy",
                    "scikit-learn",
                    "pydantic",
                    "pydantic-core",
                    "psutil",
                    "joblib",
                    "threadpoolctl",
                )
            },
        },
        "platform": platform.platform(),
        "code_sha256": {p.name: digest(p) for p in sorted(Path(__file__).parent.glob("*.py"))},
    }


def read_status(output: Path):
    status = json.loads((output / "status.json").read_text(encoding="utf-8"))
    if status["status"] == "running":
        try:
            alive = psutil.Process(status["pid"]).create_time() == status["process_started_at"]
        except psutil.NoSuchProcess, KeyError:
            alive = False
        except psutil.AccessDenied:
            return {**status, "status": "unknown", "saved_status": "running", "reason": "process access denied"}
        if not alive:
            return {**status, "status": "interrupted", "saved_status": "running", "reason": "owner process ended"}
    return status


def verify_run(output: Path):
    """Verify saved bytes and recompute the detector from observed events only."""

    def load(name):
        return json.loads((output / name).read_text(encoding="utf-8"))

    def load_rows(name):
        return [json.loads(line) for line in (output / name).read_text(encoding="utf-8").splitlines()]

    status = read_status(output)
    if status["status"] != "succeeded":
        raise ValueError("run is incomplete or failed")
    for name in ("manifest", "result", "report"):
        extension = "html" if name == "report" else "json"
        if digest(output / f"{name}.{extension}") != status[f"{name}_sha256"]:
            raise ValueError(f"checksum mismatch: {name}")
    manifest = load("manifest.json")
    if manifest["experiment_version"] != "rules-experiment.v2":
        raise ValueError("unsupported experiment version")
    if manifest["versions"] != runtime_context()["versions"]:
        raise ValueError("incompatible runtime versions; restore saved environment")
    for name, expected in manifest["content_hashes"].items():
        if Path(name).name != name or digest(output / name) != expected:
            raise ValueError(f"checksum mismatch: {name}")
    for name, expected in manifest["code_sha256"].items():
        if Path(name).name != name or digest(Path(__file__).parent / name) != expected:
            raise ValueError(f"code differs from saved experiment: {name}")
    settings = ExperimentConfig.model_validate(manifest["config"])
    events = [ObservedEvent.model_validate(row) for row in load_rows("events.jsonl")]
    truth = [Truth.model_validate(row) for row in load_rows("truth.jsonl")]
    rows = feature_rows(events, timezone_offset_minutes=settings.generator.timezone_offset_minutes)
    decisions = [
        dict(event_id=str(event.event_id), **evaluate_rules(row, settings.rules))
        for event, row in zip(events, rows, strict=True)
    ]
    recomputed_features = [dict(event_id=str(event.event_id), **row) for event, row in zip(events, rows, strict=True)]
    if recomputed_features != load_rows("features.jsonl") or decisions != load_rows("decisions.jsonl"):
        raise ValueError("recomputed detector differs")
    if validate_replay(events, load("world.json")) != load("replay.json"):
        raise ValueError("recomputed replay differs")
    split = temporal_split([e.model_dump(mode="json") for e in events], [t.model_dump(mode="json") for t in truth])
    if split != load("split.json"):
        raise ValueError("recomputed split differs")
    by_id = {str(event.event_id): i for i, event in enumerate(events)}
    idx = [by_id[eid] for eid in split["parts"]["test"]]
    metrics = classification_metrics([truth[i].is_fraud for i in idx], [decisions[i] for i in idx])
    if metrics != load("result.json")["test_metrics"]:
        raise ValueError("recomputed metrics differ")
    return {"verified": True, "recomputed_event_count": len(events), "test_metrics": metrics}


def run(output: Path, config: dict) -> dict:
    output.mkdir(parents=True, exist_ok=False)
    stage = "configuration"
    started = time.perf_counter()
    owner = {"pid": psutil.Process().pid, "process_started_at": psutil.Process().create_time()}
    try:
        write_json(output / "status.json", {"status": "running", "stage": stage, **owner})
        write_json(output / "requested-config.json", config)
        context = runtime_context()
        write_json(output / "environment.json", context)
        settings = ExperimentConfig.model_validate(config)
        resolved = settings.model_dump(mode="json")
        write_json(output / "config.json", resolved)
        stage = "generation"
        write_json(output / "status.json", {"status": "running", "stage": stage, **owner})
        data = generate(settings.generator)
        events = [e.model_dump(mode="json") for e in data.events]
        truth = [t.model_dump(mode="json") for t in data.truth]
        write_json(output / "world.json", data.world)
        for name, rows in (
            ("events", events),
            ("truth", truth),
            ("clean-events", [e.model_dump(mode="json") for e in data.clean_events]),
            ("observation-changes", data.observation_changes),
            ("mechanism-traces", data.mechanism_traces),
        ):
            write_jsonl(output / f"{name}.jsonl", rows)
        stage = "replay"
        replay = validate_replay(data.events, data.world)
        write_json(output / "replay.json", replay)
        stage = "features_and_rules"
        feature_start = time.perf_counter()
        features = feature_rows(data.events, timezone_offset_minutes=settings.generator.timezone_offset_minutes)
        feature_seconds = time.perf_counter() - feature_start
        rules_start = time.perf_counter()
        decisions = [evaluate_rules(row, settings.rules) for row in features]
        rules_seconds = time.perf_counter() - rules_start
        write_jsonl(
            output / "features.jsonl",
            [dict(event_id=e["event_id"], **row) for e, row in zip(events, features, strict=True)],
        )
        write_jsonl(
            output / "decisions.jsonl",
            [dict(event_id=e["event_id"], **row) for e, row in zip(events, decisions, strict=True)],
        )
        stage = "split"
        write_json(output / "status.json", {"status": "running", "stage": stage, **owner})
        try:
            split = temporal_split(events, truth)
        except SplitError as exc:
            write_json(output / "split.json", exc.partition)
            raise
        write_json(output / "split.json", split)
        stage = "evaluation"
        index = {event["event_id"]: i for i, event in enumerate(events)}
        test_indices = [index[event_id] for event_id in split["parts"]["test"]]

        def metrics(indices):
            return classification_metrics([truth[i]["is_fraud"] for i in indices], [decisions[i] for i in indices])

        groups = {}
        owner = {a["account_id"]: a["client_id"] for a in data.world["accounts"]}
        profiles = {c["client_id"]: c["profile"] for c in data.world["clients"]}
        for i in test_indices:
            t = truth[i]
            labels = [f"scenario:{t['scenario']}", f"profile:{profiles[owner[events[i]['source_account_id']]]}"]
            if t["legitimate_kind"]:
                labels.append(f"legitimate:{t['legitimate_kind']}")
            for label in labels:
                groups.setdefault(label, []).append(i)
        errors = [
            dict(
                event_id=events[i]["event_id"],
                error="FN" if truth[i]["is_fraud"] else "FP",
                scenario=truth[i]["scenario"],
                legitimate_kind=truth[i]["legitimate_kind"],
                occurred_at=events[i]["occurred_at"],
                amount_minor=events[i]["money"]["amount_minor"],
                features=features[i],
                decision=decisions[i],
            )
            for i in test_indices
            if truth[i]["is_fraud"] != decisions[i]["flagged"]
        ]
        write_jsonl(output / "errors.jsonl", errors)
        hashes = {
            path.name: digest(path)
            for path in sorted(output.iterdir())
            if path.is_file() and path.name not in ("status.json", "requested-config.json")
        }
        result = {
            "status": "succeeded",
            "rows": len(events),
            "fraud_rows": sum(t["is_fraud"] for t in truth),
            "test_metrics": metrics(test_indices),
            "part_metrics": {name: metrics([index[eid] for eid in ids]) for name, ids in split["parts"].items()},
            "groups": {name: metrics(indices) for name, indices in sorted(groups.items())},
            "signals_by_part": {
                name: signal_summary([events[index[eid]] for eid in ids], [truth[index[eid]] for eid in ids])
                for name, ids in split["parts"].items()
            },
            "split_sizes": {name: len(ids) for name, ids in split["parts"].items()},
            "excluded_rows": len(split["excluded"]),
            "content_hashes": hashes,
            "resources": {
                "feature_seconds": feature_seconds,
                "rules_seconds": rules_seconds,
                "elapsed_before_report_seconds": time.perf_counter() - started,
                "rss_bytes_at_evaluation_end": psutil.Process().memory_info().rss,
                "boundary": "local process; generation, replay, features, rules and evaluation; no HTTP/DB/UI; RSS not peak",
            },
            "limitations": [
                "Синтетические данные не доказывают качество на реальных банковских переводах.",
                "Правила фиксированы до генерации; score - число срабатываний, а не вероятность.",
                "Проверяется будущий период данной популяции; перенос на новых клиентов и challenge-набор впереди.",
                "Replay проверяет последовательное исполнение всех переводов; банковская политика ещё не подключена.",
                "Неизвестный сигнал не означает отсутствие риска. Перевод под влиянием обмана может выглядеть законным.",
                "Суммы подозрительных переводов не являются измерением предотвращённого ущерба.",
                "Мир замкнут: получатели постепенно становятся знакомыми. Доли сигналов по частям сохранены в отчёте.",
                "Операции организованы короткими сериями; это упрощённая временная модель, не воспроизведение реального потока.",
                "Начальные остатки - явно заданное синтетическое финансирование; они не моделируют реальные состояния клиентов.",
            ],
        }
        manifest = {
            "experiment_version": "rules-experiment.v2",
            "event_version": EVENT_VERSION,
            "feature_version": FEATURE_VERSION,
            "feature_names": list(FEATURE_NAMES),
            "feature_dtype": "float64",
            "rules_version": RULES_VERSION,
            "config": resolved,
            "threshold_selection": "fixed_before_generation; no test tuning",
            "flag_threshold": "score > 0",
            "label_for_evaluation": "is_fraud; observed_label retained separately and unused by fixed rules",
            **context,
            "content_hashes": hashes,
            "split": split,
        }
        stage = "report"
        write_json(output / "result.json", result)
        write_json(output / "manifest.json", manifest)
        (output / "report.html").write_text(render_report(result, manifest, errors), encoding="utf-8")
        write_json(
            output / "status.json",
            {
                "status": "succeeded",
                "stage": "complete",
                "manifest_sha256": digest(output / "manifest.json"),
                "result_sha256": digest(output / "result.json"),
                "report_sha256": digest(output / "report.html"),
            },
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
