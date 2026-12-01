"""Preregister, supervise, and audit the bounded credit-event policy experiment.

No final dataset is opened here. Final requires the separate whole-product gate.
Every data or fit worker verifies the immutable source and protocol registration.
"""

import argparse
import ast
import hashlib
import importlib.metadata
import json
import os
import shutil
import sys
import time
from pathlib import Path

import numpy as np

from scripts.phase4.event_policy_projector import BASE_FEATURES, FEATURE_NAMES, HISTORY_FEATURES
from scripts.phase4.issue9_supervisor import ResourceLimits, check_preflight, supervise_stage

ROOT = Path(__file__).resolve().parents[2]
OLD = Path(os.environ.get("SAFEFLOW_LEGACY_CYCLE13", ROOT / ".local/phase4/lab-quality/cycle13-20260928"))
WORLDS = (
    "nominal",
    "increased_mixed_use",
    "quarter_manager_device_rotation",
    "delayed_noisy_reports",
    "more_stolen_keys",
    "single_use_recipients",
)
RECIPES = ("M0", "M1", "M2", "M3")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_closure():
    pending = [p.relative_to(ROOT).as_posix() for p in (ROOT / "scripts/phase4").glob("*event_policy*.py")]
    found = set()
    while pending:
        name = pending.pop()
        if name in found:
            continue
        found.add(name)
        for node in ast.walk(ast.parse((ROOT / name).read_text(encoding="utf-8-sig"))):
            modules = (
                [node.module]
                if isinstance(node, ast.ImportFrom) and node.module
                else [v.name for v in node.names]
                if isinstance(node, ast.Import)
                else []
            )
            for module in modules:
                if module.split(".")[0] not in ("bank", "scripts", "safeflow"):
                    continue
                path = module.replace(".", "/") + ".py"
                if (ROOT / path).is_file():
                    pending.append(path)
    return sorted(found)


def rule_configs():
    return [dict(mode="rules", strength=s, reaction=r) for s in (1, 2, 4) for r in ("verify", "hold")]


def model_configs():
    return [dict(mode="ml", reaction=r) for r in ("verify", "hold")] + [
        dict(mode="hybrid", strength=s, reaction=r) for s in (1, 2, 4) for r in ("verify", "hold")
    ]


def development_gate(protocol, groups, control_validation=None):
    """Positive route requires a protocol-bound, pre-audit control validation.

    This precondition does not infer a new AUC cutoff from inspected results.
    A future control design and its validation must be agreed and registered
    separately; missing, unverified and invalid controls always fail closed.
    """
    expected = {
        f"{family}-{prevalence}-{stress}"
        for family in range(len(protocol["seeds"]["audit"]))
        for prevalence in protocol["prevalences"]
        for stress in protocol["stress"]
    }
    valid_control = (
        isinstance(control_validation, dict)
        and control_validation.get("status") == "valid"
        and control_validation.get("registered_before_audit") is True
    )
    return bool(valid_control and set(groups) == expected and all(row["passed"] for row in groups.values()))


def freeze(output):
    output = Path(output)
    if output.exists():
        raise ValueError("fresh_registration_required")
    # Read indexes only, never archived test partitions or new final data.
    old = []
    for world in WORLDS:
        index = OLD / "worlds" / world / "datasets.json"
        for row in read(index):
            path = index.parent / row["matrix"]
            if digest(path) != row["matrix_sha256"]:
                raise ValueError("archived_matrix_changed")
            old.append(
                dict(
                    world=world,
                    dataset_id=row["dataset_id"],
                    path=str(path),
                    sha256=row["matrix_sha256"],
                    seed=row["seed"],
                    prevalence=row["prevalence"],
                )
            )
    if len(old) != 32:
        raise ValueError("exact_old32_required")
    protocol = dict(
        version="credit-event-policy.v1",
        declared_on="29-09-2026",
        status="frozen_before_new_data_or_fit",
        seeds=dict(
            train=[91001, 91002, 91003],
            tuning=[92001, 92002, 92003],
            audit=[93001, 93002, 93003],
            final_reserved=[94001, 94002, 94003],
        ),
        rows_per_group=60000,
        train_prevalence=0.05,
        prevalences=[0.01, 0.05],
        stress=["primary", "S1", "S2", "S3", "S4"],
        stress_quality_required=["primary", "S1", "S2"],
        S1="external sources absent from this bank-available feature contract, therefore paired identity control; own device history retained",
        null_control_validation=dict(status="unverified", registered_before_audit=False),
        new_final_access="closed_until_whole_product_review_and_development_pass",
        split="independent owners, seed families and 30-day histories; no event-level random split",
        current_features=list(FEATURE_NAMES),
        base_features=list(BASE_FEATURES),
        recipe_features={
            r: list(
                BASE_FEATURES if r in ("M0", "M1") else BASE_FEATURES + HISTORY_FEATURES if r == "M2" else FEATURE_NAMES
            )
            for r in RECIPES
        },
        fit_schedule=[f"{r}-{family}" for r in RECIPES for family in range(3)],
        demonstration_family=0,
        maximum_fit_attempts=20,
        main_fit_attempts=12,
        reserve_fit_attempts=6,
        repair_fit_attempts=2,
        xgboost=dict(
            n_estimators=250,
            learning_rate=0.05,
            max_depth=4,
            min_child_weight=1,
            tree_method="hist",
            max_bin=128,
            subsample=1.0,
            colsample_bytree=1.0,
            n_jobs=1,
            random_state=20260929,
            eval_metric="logloss",
        ),
        rules=rule_configs(),
        model_policies=model_configs(),
        threshold_algorithm="41 pooled tuning score quantiles from .90 to1 inclusive plus1.000001; one global threshold; feasible first, max macro recall, lowest worst lawful intervention, registered policy order, higher threshold",
        selection="choose recipe on family0 tuning only; other families are robustness controls, never best-seed selection; rules comparator selected tuning and frozen before audit",
        primary_gates=dict(
            recall=0.6,
            app_recall=0.5,
            ato_recall=0.5,
            false_intervention_per1000=10,
            hard_per1000=1,
            affected_owners_per1000=50,
        ),
        intervals=dict(
            unit="owner preserving all cases/accounts; prevalence/stress versions paired",
            draws=300,
            seed=99001,
            level=0.95,
            gate="point estimates; intervals reported, not population limit proof",
        ),
        response=dict(
            confirm=0.9,
            cancel=0.05,
            timeout=0.05,
            delay_seconds=[30, 180],
            seed_scope="instruction pre-policy, independent intent",
            verify_seconds=600,
            hold_seconds=86400,
        ),
        labels=dict(
            missing_probability=0.03,
            receipt="fixed post-horizon label extraction, independent intent; no claim of realistic selected/delayed-label process",
        ),
        causal_assumptions=dict(
            owners=3000,
            requests_per_owner=20,
            fraud_requests_per_case=3,
            app_fraction=0.6,
            ato_fraction=0.4,
            app_unshifted_fraction=1 / 3,
            lawful_urgent_probability=0.12,
            credit_limit_minor=10000000,
            initial_cash_minor=10000000,
            bank_credit="actual scored card draw at request9 replaces ordinary lawful request; cash becomes available only after settlement",
            external_cash="salary/own topup are exogenous dated funding, not spending instructions",
        ),
        rp3=dict(
            trigger="tuning only: at least50 missed fraud and50 lawful in exact aggregate collision groups with differing ordered public sequence; no collisions means no demonstrated information loss; then independent held subset must show >=.1 order separation",
            sequence_length=32,
            hidden_size=64,
            epochs=20,
            patience=3,
            learning_rate=0.001,
            batch_size=256,
            variants=["ordered", "shuffled", "current_only"],
            families=[0, 1],
            max_seconds_per_fit=900,
        ),
        old32=old,
        old32_gate=dict(recall=0.6, fpr=0.005, precision=0.5),
        old32_compatibility="M0/M1 five shared public features only; M2/M3 unavailable financial sources explicitly incompatible; validation/stress partitions only, no test access",
        resources=dict(
            logical_cpu_affinity=4,
            numerical_library_threads=1,
            sampled_total_rss_bytes=5 * 1024**3,
            windows_job_commit_bytes=6 * 1024**3,
            minimum_free_ram_before_start_bytes=10 * 1024**3,
            minimum_free_disk_before_start_bytes=20 * 1024**3,
            maximum_new_output_bytes=8 * 1024**3,
            sampling_interval_seconds=1,
            per_fit_wall_seconds=600,
            total_wall_seconds=5400,
            max_simultaneous_fit_workers=1,
        ),
        budgets=dict(main_seconds=5400, reserve_seconds=3600, repair_seconds=1800, total_seconds=10800),
        versions={
            name: importlib.metadata.version(name) for name in ("numpy", "scikit-learn", "xgboost", "joblib", "psutil")
        },
        python=sys.version,
        executable=sys.executable,
    )
    output.mkdir(parents=True)
    sources = {name: digest(ROOT / name) for name in source_closure()}
    for name in sources:
        target = output / "source-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    write(output / "protocol.json", protocol)
    write(
        output / "registration.json",
        dict(protocol_sha256=digest(output / "protocol.json"), sources=sources, created_before_data=True),
    )
    return dict(path=str(output / "protocol.json"), sha256=digest(output / "protocol.json"), source_files=len(sources))


def amend_pre_fit(previous, output):
    """Preserve the original freeze; bind a reviewed mechanical pre-fit repair.

    Reuse only completed hash-checked train data. Never copy audit/final/choices.
    No parameter, seed, split, or monetary generator change is permitted here.
    """
    previous = Path(previous)
    output = Path(output)
    if output.exists() or (previous / "attempts.json").exists() or (previous / "selection.json").exists():
        raise ValueError("amendment_requires_zero_fit_attempts_and_fresh_destination")
    old = read(previous / "registration.json")
    read(previous / "protocol.json")
    if digest(previous / "protocol.json") != old["protocol_sha256"]:
        raise ValueError("original_protocol_changed")
    sources = {name: digest(ROOT / name) for name in source_closure()}
    for name in (
        "bank/credit_engine.py",
        "scripts/phase4/event_policy_world.py",
        "scripts/phase4/event_policy_projector.py",
    ):
        if sources[name] != old["sources"][name]:
            raise ValueError("generator_or_money_amendment_forbidden")
    output.mkdir(parents=True)
    shutil.copy2(previous / "protocol.json", output / "protocol.json")
    for name in sources:
        target = output / "source-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    used = sum(read(path)["elapsed_seconds"] for path in previous.glob("resources-*.json"))
    if (previous / "amendment.json").exists():
        used += read(previous / "amendment.json")["compute_seconds_already_used"]
    amendment = dict(
        original_registration=str(previous / "registration.json"),
        original_registration_sha256=digest(previous / "registration.json"),
        original_protocol_sha256=old["protocol_sha256"],
        reason="Mechanical pre-fit repairs: suppress policy actions for unfunded requests while retaining fraud misses; map legacy missing booleans from zero-plus-flag to NaN-plus-flag. Also enforce feasible-first selection, complete-fit gate, missed-only RP3, comparator admissibility and full promised cluster intervals/cancel wait. Seeds, data generator, gates, model recipes unchanged.",
        fit_attempts_before_repair=0,
        compute_seconds_already_used=used,
        source_changes={
            name: dict(before=old["sources"].get(name), after=value)
            for name, value in sources.items()
            if old["sources"].get(name) != value
        },
        red_green="EligibilityTests: [2] before, [0] after. LegacyMappingTests: missing value 0 before, NaN with missing flag1 after.",
    )
    write(output / "amendment.json", amendment)
    write(
        output / "registration.json",
        dict(
            protocol_sha256=old["protocol_sha256"],
            sources=sources,
            created_before_data=False,
            original_freeze_before_data=True,
            amendment_sha256=digest(output / "amendment.json"),
        ),
    )
    for split in ("train", "tuning", "null"):
        for path in data_paths(previous, split):
            if not path.with_suffix(".json").exists():
                continue
            load_data(path)
            target = output / "data" / split / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            shutil.copy2(path.with_suffix(".json"), target.with_suffix(".json"))
    return dict(
        path=str(output),
        protocol_sha256=old["protocol_sha256"],
        amendment_sha256=digest(output / "amendment.json"),
        compute_seconds_already_used=used,
    )


def _verify_source_binding(output, source_root):
    output = Path(output)
    reg = read(output / "registration.json")
    if digest(output / "protocol.json") != reg["protocol_sha256"]:
        raise ValueError("protocol_changed")
    for kind in ("recovery", "amendment"):
        if kind + "_sha256" in reg and digest(output / (kind + ".json")) != reg[kind + "_sha256"]:
            raise ValueError(kind + "_changed")
    for name, expected in reg["sources"].items():
        if digest(Path(source_root) / name) != expected:
            raise ValueError("source_changed:" + name)
    return read(output / "protocol.json")


def verify(output):
    """Bind workers to CURRENT execution sources; no archive fallback."""
    return _verify_source_binding(output, ROOT)


def verify_snapshot(output):
    """Read-only archive check, never permission to execute current workers."""
    output = Path(output)
    _verify_source_binding(output, output / "source-snapshot")
    return dict(
        protocol_sha256=digest(output / "protocol.json"),
        source_files=len(read(output / "registration.json")["sources"]),
        snapshot_verified=True,
        current_execution_sources_verified=False,
    )


def save_data(path, arrays, metadata):
    path = Path(path)
    if path.exists():
        raise ValueError("data_already_materialized")
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, **arrays)
    write(path.with_suffix(".json"), dict(metadata, sha256=digest(path)))


def load_data(path):
    path = Path(path)
    if digest(path) != read(path.with_suffix(".json"))["sha256"]:
        raise ValueError("data_changed")
    with np.load(path, allow_pickle=False) as z:
        return {k: z[k] for k in z.files}


def data_paths(output, split):
    return sorted((Path(output) / "data" / split).glob("*.npz"))


def prepare(output, split, family=None):
    from scripts.phase4.event_policy_world import world

    p = verify(output)
    output = Path(output)
    if split not in ("train", "tuning", "audit", "null"):
        raise ValueError("final_not_authorized")
    if split == "audit" and not (output / "selection.json").exists():
        raise ValueError("audit_before_selection")
    seeds = p["seeds"]["audit" if split == "null" else split]
    for f, seed in enumerate(seeds):
        if family is not None and f != family:
            continue
        for prevalence in [p["train_prevalence"]] if split == "train" else p["prevalences"]:
            for stress in p["stress"] if split == "audit" else ["null"] if split == "null" else ["primary"]:
                target = output / "data" / split / f"{f}-{prevalence}-{stress}.npz"
                if target.exists():
                    continue
                started = time.monotonic()
                arrays, meta = world(
                    seed, prevalence, n=p["rows_per_group"], stress=stress, retain_trace=split == "train" and f == 0
                )
                meta["generation_seconds"] = time.monotonic() - started
                if meta["fraud_cases"] < 150:
                    raise ValueError("insufficient_fraud_cases")
                if split == "audit" and not (output / "selection.json").exists():
                    raise ValueError("audit_before_selection")
                save_data(target, arrays, meta)
                print(json.dumps(dict(prepared=str(target), seconds=meta["generation_seconds"])), flush=True)
        if split == "null":
            break


def old_data(p, family=None, *, training=False):
    result = []
    for row in p["old32"]:
        if training and (row["world"] != "nominal" or row["seed"] != 83001 + family):
            continue
        if digest(row["path"]) != row["sha256"]:
            raise ValueError("old_matrix_changed")
        with np.load(row["path"], allow_pickle=False) as z:
            mask = z["part"] == (
                "train" if training else "stress" if row["world"] == "single_use_recipients" else "validation"
            )
            x = z["X"][mask]
            result.append(
                (
                    row,
                    np.column_stack(
                        [
                            np.rint(x[:, 0] * 100),
                            np.where(x[:, 9] > 0, np.nan, x[:, 7]),
                            x[:, 9],
                            np.where(x[:, 10] > 0, np.nan, x[:, 8]),
                            x[:, 10],
                        ]
                    ).astype(np.float64),
                    z["observed_labels"][mask] if training else z["is_fraud"][mask],
                )
            )
    return result


def columns(p, recipe):
    return [FEATURE_NAMES.index(n) for n in p["recipe_features"][recipe]]


def fit(output, name):
    import joblib
    from xgboost import XGBClassifier

    from scripts.phase4.event_policy_metrics import choose

    p = verify(output)
    output = Path(output)
    if name not in p["fit_schedule"]:
        raise ValueError("unregistered_fit")
    recipe, fs = name.split("-")
    family = int(fs)
    target = output / "models" / name
    if target.exists():
        raise ValueError("fit_already_attempted")
    target.mkdir(parents=True)
    write(target / "state.json", dict(status="started", fit_attempted=True))
    if recipe == "M0":
        old = old_data(p, family, training=True)
        x = np.concatenate([d[1] for d in old])
        y = np.concatenate([d[2] for d in old])
    else:
        data = load_data(output / "data/train" / f"{family}-0.05-primary.npz")
        x = data["X"][:, columns(p, recipe)]
        y = data["observed"]
    m = y >= 0
    model = XGBClassifier(**p["xgboost"])
    started = time.monotonic()
    model.fit(x[m], y[m])
    duration = time.monotonic() - started
    joblib.dump(model, target / "model.joblib")
    reload = joblib.load(target / "model.joblib")
    if not np.array_equal(model.predict_proba(x[:1000]), reload.predict_proba(x[:1000])):
        raise ValueError("reload_parity_failed")
    groups = [load_data(path) for path in data_paths(output, "tuning")]
    scores = [model.predict_proba(d["X"][:, columns(p, recipe)])[:, 1] for d in groups]
    choice = choose(groups, scores, p["model_policies"])
    old_choice = choose(groups, scores, [c for c in p["model_policies"] if c["mode"] == "ml"])
    write(target / "old-choice.json", old_choice)
    np.savez_compressed(target / "tuning-scores.npz", **{str(j): s for j, s in enumerate(scores)})
    write(target / "choice.json", choice)
    write(
        target / "state.json",
        dict(
            status="complete",
            fit_attempted=True,
            fit_seconds=duration,
            rows=int(m.sum()),
            model_sha256=digest(target / "model.joblib"),
            choice_sha256=digest(target / "choice.json"),
            reload_parity=True,
            recipe=recipe,
            family=family,
        ),
    )


def select(output):
    from scripts.phase4.event_policy_metrics import actions, choose

    p = verify(output)
    output = Path(output)
    if (output / "selection.json").exists():
        raise ValueError("selection_already_frozen")
    groups = [load_data(path) for path in data_paths(output, "tuning")]
    baseline = choose(groups, None, p["rules"])
    choices = {}
    for name in p["fit_schedule"]:
        path = output / "models" / name / "choice.json"
        if not path.exists() or read(path.parent / "state.json").get("status") != "complete":
            raise ValueError("incomplete_fit_schedule:" + name)
        choices[name] = read(path)
    # Demonstration seed fixed, other seed fits retained as robustness evidence.
    eligible = {name: c for name, c in choices.items() if name.endswith("-0") and c["feasible"]}
    winner = max(eligible, key=lambda n: eligible[n]["macro_recall"], default=None)
    selected = dict(kind="rules", config=baseline["config"])
    if winner and (not baseline["feasible"] or eligible[winner]["macro_recall"] > baseline["macro_recall"]):
        selected = dict(kind="model", name=winner, config=eligible[winner]["config"])
    # Exact aggregate collisions are a conservative observable information-loss test.
    # Equality is before labels; inspect mixed labels only after groups are formed.
    collision_fraud = collision_lawful = 0
    scores = None
    if selected["kind"] == "model":
        with np.load(output / "models" / selected["name"] / "tuning-scores.npz", allow_pickle=False) as z:
            scores = [z[str(j)] for j in range(len(groups))]
    for j, d in enumerate(groups):
        missed = d["y"].astype(bool) & (actions(d, selected["config"], None if scores is None else scores[j]) == 0)
        _, inverse, counts = np.unique(
            np.nan_to_num(d["X"], nan=-1), axis=0, return_inverse=True, return_counts=True, equal_nan=True
        )
        for group in np.flatnonzero(counts > 1):
            idx = np.flatnonzero(inverse == group)
            if len(np.unique(d["sequence"][idx].reshape(len(idx), -1), axis=0)) < 2:
                continue
            if d["y"][idx].min() != d["y"][idx].max():
                collision_fraud += int(missed[idx].sum())
                collision_lawful += int((1 - d["y"][idx]).sum())
    rp3 = dict(
        status="not_applicable_no_demonstrated_aggregate_information_loss",
        collision_fraud=collision_fraud,
        collision_lawful=collision_lawful,
        audit_unopened=True,
        fit_attempts=0,
    )
    if collision_fraud >= 50 and collision_lawful >= 50:
        rp3["status"] = "requires_reserved_order_separation_check_before_audit"
        write(output / "rp3-trigger.json", rp3)
        raise ValueError("rp3_conditional_branch_requires_pre_audit_order_check")
    result = dict(selected=selected, rules_comparator=baseline, choices=choices, rp3=rp3, final_opened=False)
    write(output / "selection.json", result)
    return result


def evaluate(output):
    import joblib

    from scripts.phase4.event_policy_metrics import actions, cluster_intervals, metrics

    p = verify(output)
    output = Path(output)
    selection = read(output / "selection.json")
    models = {name: joblib.load(output / "models" / name / "model.joblib") for name in selection["choices"]}
    results = {name: {} for name in models}
    results["rules"] = {}
    selected_actions = []
    rule_actions = []
    primary_data = []
    for path in data_paths(output, "audit"):
        d = load_data(path)
        group = path.stem
        stress = group.split("-")[-1]
        required = stress in p["stress_quality_required"]
        a = actions(d, selection["rules_comparator"]["config"])
        results["rules"][group] = metrics(d, a, require_quality=required)
        results["rules"][group]["intervals"] = cluster_intervals(d, a)
        predictions = {"rules": a}
        for name, model in models.items():
            score = model.predict_proba(d["X"][:, columns(p, name.split("-")[0])])[:, 1]
            action = actions(d, selection["choices"][name]["config"], score)
            results[name][group] = metrics(d, action, require_quality=required)
            results[name][group]["intervals"] = cluster_intervals(d, action)
            predictions[name] = action
        np.savez_compressed(output / "predictions" / path.name, **predictions)
        if stress == "primary":
            primary_data.append(d)
            rule_actions.append(a)
            selected_actions.append(predictions[selection["selected"].get("name", "rules")])
    selected_name = selection["selected"].get("name", "rules")
    dev_pass = development_gate(p, results[selected_name], p.get("null_control_validation"))
    # Paired bootstrap reuses the same owner draws for two prevalence versions.
    rng = np.random.default_rng(99001)
    differences = []
    for _ in range(300):
        draws = {f: rng.integers(0, 3000, 3000) for f in range(3)}
        rec = []
        for j, (d, a, b) in enumerate(zip(primary_data, selected_actions, rule_actions, strict=True)):
            family = j // 2
            multiplicity = np.bincount(draws[family], minlength=3000)[d["owner"]]
            y = d["y"].astype(bool)
            rec.append(
                float(
                    np.sum(multiplicity * y * ((a > 0).astype(int) - (b > 0).astype(int)))
                    / max(1, np.sum(multiplicity * y))
                )
            )
        differences.append(float(np.mean(rec)))
    delta = float(
        np.mean(
            [
                results[selected_name][g]["recall"] - results["rules"][g]["recall"]
                for g in results["rules"]
                if g.endswith("primary")
            ]
        )
    )
    interval = np.quantile(differences, [0.025, 0.975]).tolist()
    old_results = {}
    for row, x, y in old_data(p):
        group = row["world"] + "/" + row["dataset_id"]
        old_results[group] = {}
        for name, model in models.items():
            if name.split("-")[0] not in ("M0", "M1"):
                old_results[group][name] = {"status": "schema_incompatible_financial_sources_absent"}
                continue
            config = read(output / "models" / name / "old-choice.json")["config"]
            if config["mode"] == "hybrid":
                old_results[group][name] = {"status": "schema_incompatible_hybrid_financial_rules"}
                continue
            pred = model.predict_proba(x)[:, 1] >= config["threshold"]
            y = y.astype(bool)
            tp = int((pred & y).sum())
            fp = int((pred & ~y).sum())
            fn = int((~pred & y).sum())
            tn = int((~pred & ~y).sum())
            recall = tp / max(1, tp + fn)
            fpr = fp / max(1, fp + tn)
            precision = tp / max(1, tp + fp)
            old_results[group][name] = dict(
                tp=tp,
                fp=fp,
                fn=fn,
                tn=tn,
                recall=recall,
                fpr=fpr,
                precision=precision,
                passed=recall >= 0.6 and fpr <= 0.005 and precision >= 0.5,
            )
    null_controls = {}
    from sklearn.metrics import roc_auc_score

    for path in data_paths(output, "null"):
        d = load_data(path)
        null_controls[path.stem] = {}
        for name, model in models.items():
            score = model.predict_proba(d["X"][:, columns(p, name.split("-")[0])])[:, 1]
            null_controls[path.stem][name] = {
                "auc": float(roc_auc_score(d["y"], score)),
                "interpretation": "AUC alone does not validate a no-signal control; independent preregistered control validation is required.",
            }
    summary = dict(
        null_controls=null_controls,
        control_validation=p.get("null_control_validation", {"status": "unverified", "registered_before_audit": False}),
        status="development_passed_pending_product_review" if dev_pass else "quality_target_not_met",
        selected=selection["selected"],
        development_passed=dev_pass,
        final_opened=False,
        rp3=selection["rp3"],
        ml_macro_recall_delta=delta,
        ml_paired_interval95=interval,
        rules_comparator_admissible=all(m["inconvenience_passed"] for m in results["rules"].values()),
        ml_advantage_proven=dev_pass
        and all(m["inconvenience_passed"] for m in results["rules"].values())
        and delta >= 0.02
        and interval[0] > 0,
        groups=results,
        old32=old_results,
        limitations=[
            "synthetic assumptions, no real-bank efficacy",
            "point gates plus owner intervals; only three world families",
            "observed training labels use independent missingness, not empirically fitted selected/delayed labels",
            "frozen replay intervention recall is not prevented loss",
            "final remains closed pending whole-product review",
        ],
    )
    write(output / "results.json", summary)
    # Only selected public policy and hashes are exported, no private labels.
    artifact = dict(
        version=p["version"],
        quality_status=summary["status"],
        policy=selection["selected"]["config"],
        feature_names=p["recipe_features"].get(selected_name.split("-")[0], []),
        projector_sha256=digest(ROOT / "scripts/phase4/event_policy_projector.py"),
        protocol_sha256=digest(output / "protocol.json"),
        model_path=str(output / "models" / selected_name / "model.joblib") if selected_name != "rules" else None,
    )
    write(output / "deployment.json", artifact)
    return {
        "status": summary["status"],
        "selected": selected_name,
        "groups": len(results[selected_name]),
        "old32": len(old_results),
        "final_opened": False,
    }


def run(output):
    output = Path(output)
    p = verify(output)
    limits = ResourceLimits.from_protocol(p["resources"])
    check_preflight(output, limits)
    if (output / "supervision.json").exists():
        raise ValueError("run_already_attempted")
    started = time.monotonic() - (
        read(output / "amendment.json")["compute_seconds_already_used"] if (output / "amendment.json").exists() else 0
    )
    reports = []
    attempts = []

    def stage(name, command, is_fit=False):
        verify(output)
        if is_fit:
            attempts.append(dict(name=name, reserved_before_launch=True))
            write(output / "attempts.json", attempts)
        report = supervise_stage(
            output,
            [sys.executable, "-m", "scripts.phase4.event_policy_run", *command, str(output)],
            limits=limits,
            stage=name,
            total_started=started,
            is_fit=is_fit,
        )
        reports.append(report)
        write(
            output / "supervision.json",
            dict(reports=reports, attempts=attempts, elapsed_seconds=time.monotonic() - started),
        )
        return report["status"] == "succeeded"

    if not stage("prepare-pilot", ["--worker", "prepare-train0"]):
        return {"status": "preparation_failed"}
    pilot = read(next((output / "data/train").glob("*.json")))
    estimate = pilot["generation_seconds"] * 48 + 12 * 600 + 600
    # Fit ceiling is not an expected duration; pre-fit resource projection uses a
    # conservative 60-second XGB estimate, then the actual registered M0 pilot.
    estimated_expected = pilot["generation_seconds"] * 48 + 12 * 60 + 600
    write(
        output / "resource-estimate.json",
        dict(
            generation_groups_including_final=48,
            measured_one_group_seconds=pilot["generation_seconds"],
            ceiling_seconds=estimate,
            expected_seconds=estimated_expected,
            includes_old32_evaluation=True,
            final_not_generated=True,
        ),
    )
    if estimated_expected > p["budgets"]["main_seconds"]:
        return {"status": "resource_scope_requires_review_before_fit", "estimated_seconds": estimated_expected}
    if not stage("prepare-development", ["--worker", "prepare-development"]):
        return {"status": "preparation_failed"}
    failed_fits = []
    for name in p["fit_schedule"]:
        if not stage("fit-" + name, ["--worker", "fit-" + name], is_fit=True):
            failed_fits.append(name)
            break
    if failed_fits:
        write(
            output / "incomplete.json",
            dict(
                status="fit_incomplete",
                failed_fits=failed_fits,
                selection_opened=False,
                audit_opened=False,
                not_a_scientific_negative=True,
            ),
        )
        return {"status": "fit_incomplete", "failed_fits": failed_fits}
    if not stage("selection", ["--worker", "select"]):
        return {"status": "selection_incomplete"}
    if not stage("prepare-audit", ["--worker", "prepare-audit"]):
        return {"status": "audit_preparation_failed"}
    (output / "predictions").mkdir(exist_ok=True)
    if not stage("evaluate", ["--worker", "evaluate"]):
        return {"status": "evaluation_incomplete"}
    return read(output / "results.json")["status"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--amend", type=Path)
    parser.add_argument("--verify-snapshot", type=Path)
    parser.add_argument("--worker")
    parser.add_argument("output", type=Path, nargs="?")
    args = parser.parse_args()
    if args.verify_snapshot:
        result = verify_snapshot(args.verify_snapshot)
    elif args.amend:
        result = amend_pre_fit(args.amend, args.output)
    elif args.freeze:
        result = freeze(args.freeze)
    elif args.run:
        result = run(args.run)
    elif args.worker:
        output = args.output
        task = args.worker
        if task == "prepare-train0":
            result = prepare(output, "train", 0)
        elif task == "prepare-development":
            prepare(output, "train")
            prepare(output, "tuning")
            result = prepare(output, "null")
        elif task == "prepare-audit":
            result = prepare(output, "audit")
        elif task.startswith("fit-"):
            result = fit(output, task[4:])
        elif task == "select":
            result = select(output)
        elif task == "evaluate":
            result = evaluate(output)
        else:
            raise ValueError("unknown_worker")
    else:
        parser.error("action required")
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
