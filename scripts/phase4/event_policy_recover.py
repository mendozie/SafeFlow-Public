"""Mechanical post-fit scoring recovery; never retrain or alter a saved estimator."""

import argparse
import json
import shutil
import sys
import time
from pathlib import Path

import numpy as np

from scripts.phase4.event_policy_run import (
    ROOT,
    columns,
    data_paths,
    digest,
    load_data,
    old_data,
    read,
    source_closure,
    verify,
    write,
)
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage


def register(previous, output):
    previous = Path(previous)
    output = Path(output)
    if output.exists() or (previous / "selection.json").exists():
        raise ValueError("fresh_recovery_before_selection_required")
    old = read(previous / "registration.json")
    p = read(previous / "protocol.json")
    if digest(previous / "protocol.json") != old["protocol_sha256"]:
        raise ValueError("protocol_changed")
    if len(read(previous / "attempts.json")) != 12:
        raise ValueError("exact_twelve_consumed_attempts_required")
    sources = {name: digest(ROOT / name) for name in source_closure()}
    for name in (
        "bank/credit_engine.py",
        "scripts/phase4/event_policy_world.py",
        "scripts/phase4/event_policy_projector.py",
    ):
        if sources[name] != old["sources"][name]:
            raise ValueError("money_or_generator_changed")
    models = {}
    for name in p["fit_schedule"]:
        log = previous / f"worker-fit-{name}.log"
        if "OverflowError: Python integer 86400 out of bounds for int16" not in log.read_text(encoding="utf-8"):
            raise ValueError("unexpected_failure_requires_diagnosis")
        path = previous / "models" / name / "model.joblib"
        models[name] = {
            "path": str(path.resolve()),
            "sha256": digest(path),
            "original_worker_resource_sha256": digest(previous / f"resources-fit-{name}.json"),
        }
    used = (
        sum(read(path)["elapsed_seconds"] for path in previous.glob("resources-*.json"))
        + read(previous / "amendment.json")["compute_seconds_already_used"]
    )
    output.mkdir(parents=True)
    shutil.copy2(previous / "protocol.json", output / "protocol.json")
    shutil.copy2(previous / "attempts.json", output / "attempts.json")
    for name in sources:
        target = output / "source-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    recovery = dict(
        previous=str(previous.resolve()),
        previous_registration_sha256=digest(previous / "registration.json"),
        protocol_sha256=old["protocol_sha256"],
        reason="NumPy int16 delay cannot represent86400; promote delay to int64 in reporting only. Every estimator was serialized before failure. Resume scoring, never refit.",
        models=models,
        consumed_fit_attempts=12,
        additional_fit_attempts=0,
        compute_seconds_already_used=used,
        source_changes={
            name: {"before": old["sources"].get(name), "after": v}
            for name, v in sources.items()
            if old["sources"].get(name) != v
        },
    )
    write(output / "recovery.json", recovery)
    write(
        output / "registration.json",
        dict(
            protocol_sha256=old["protocol_sha256"],
            sources=sources,
            original_freeze_before_data=True,
            recovery_sha256=digest(output / "recovery.json"),
        ),
    )
    for split in ("train", "tuning", "null"):
        for path in data_paths(previous, split):
            load_data(path)
            target = output / "data" / split / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            shutil.copy2(path.with_suffix(".json"), target.with_suffix(".json"))
    for name, row in models.items():
        target = output / "models" / name
        target.mkdir(parents=True)
        shutil.copy2(row["path"], target / "model.joblib")
        shutil.copy2(previous / "models" / name / "state.json", target / "original-state.json")
    return {
        "path": str(output),
        "recovery_sha256": digest(output / "recovery.json"),
        "compute_seconds_already_used": used,
        "fit_attempts": 12,
        "additional_fit_attempts": 0,
    }


def score_existing(output, name):
    import joblib

    from scripts.phase4.event_policy_metrics import choose

    output = Path(output)
    p = verify(output)
    recovery = read(output / "recovery.json")
    target = output / "models" / name
    if (target / "state.json").exists():
        raise ValueError("scoring_already_attempted")
    if digest(target / "model.joblib") != recovery["models"][name]["sha256"]:
        raise ValueError("estimator_changed")
    recipe, fs = name.split("-")
    family = int(fs)
    model = joblib.load(target / "model.joblib")
    groups = [load_data(path) for path in data_paths(output, "tuning")]
    scores = [model.predict_proba(d["X"][:, columns(p, recipe)])[:, 1] for d in groups]
    reloaded = joblib.load(target / "model.joblib")
    if not np.array_equal(scores[0], reloaded.predict_proba(groups[0]["X"][:, columns(p, recipe)])[:, 1]):
        raise ValueError("reload_parity_failed")
    choice = choose(groups, scores, p["model_policies"])
    old_choice = choose(groups, scores, [c for c in p["model_policies"] if c["mode"] == "ml"])
    if recipe == "M0":
        rows = sum(int((part[2] >= 0).sum()) for part in old_data(p, family, training=True))
    else:
        rows = int((load_data(output / "data/train" / f"{family}-0.05-primary.npz")["observed"] >= 0).sum())
    np.savez_compressed(target / "tuning-scores.npz", **{str(j): score for j, score in enumerate(scores)})
    write(target / "choice.json", choice)
    write(target / "old-choice.json", old_choice)
    write(
        target / "state.json",
        dict(
            status="complete",
            fit_attempted=True,
            fit_repeated=False,
            fit_seconds=None,
            fit_duration_note="Original worker elapsed is an upper bound; exact fit time was not persisted before post-fit failure.",
            rows=rows,
            model_sha256=digest(target / "model.joblib"),
            choice_sha256=digest(target / "choice.json"),
            reload_parity=True,
            recipe=recipe,
            family=family,
            recovered_scoring=True,
        ),
    )


def run(output):
    output = Path(output)
    p = verify(output)
    recovery = read(output / "recovery.json")
    limits = ResourceLimits.from_protocol(p["resources"])
    if (output / "supervision.json").exists():
        raise ValueError("recovery_already_attempted")
    started = time.monotonic() - recovery["compute_seconds_already_used"]
    reports = []

    def stage(name, module, args):
        verify(output)
        report = supervise_stage(
            output,
            [sys.executable, "-m", module, *args],
            limits=limits,
            stage=name,
            total_started=started,
            is_fit=False,
        )
        reports.append(report)
        write(
            output / "supervision.json",
            dict(
                reports=reports,
                consumed_fit_attempts=12,
                additional_fit_attempts=0,
                elapsed_seconds=time.monotonic() - started,
            ),
        )
        return report["status"] == "succeeded"

    for name in p["fit_schedule"]:
        if not stage("rescore-" + name, "scripts.phase4.event_policy_recover", ["--score", name, str(output)]):
            return {"status": "scoring_recovery_incomplete", "candidate": name, "additional_fit_attempts": 0}
    for task in ("select", "prepare-audit", "evaluate"):
        if task == "evaluate":
            (output / "predictions").mkdir()
        if not stage(task, "scripts.phase4.event_policy_run", ["--worker", task, str(output)]):
            return {"status": task + "_incomplete", "additional_fit_attempts": 0}
    return read(output / "results.json")["status"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--register", type=Path)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--score")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.register:
        result = register(args.register, args.output)
    elif args.run:
        result = run(args.output)
    elif args.score:
        result = score_existing(args.output, args.score)
    else:
        parser.error("action required")
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
