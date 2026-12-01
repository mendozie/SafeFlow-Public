"""Fixed learner stages for registered event-world v2 research."""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from scripts.phase4.event_policy_metrics import actions, choose, metrics
from scripts.phase4.event_policy_projector import FEATURE_NAMES
from scripts.phase4.event_prefix_v2 import PREFIX_FEATURE_NAMES
from scripts.phase4.event_v2_run import digest, read_json, save_json


def semantic_json(value):
    """Serialize recorded runtime parameters without erasing nonfinite semantics."""
    if isinstance(value, np.generic):
        return semantic_json(value.item())
    if isinstance(value, np.ndarray):
        return semantic_json(value.tolist())
    if isinstance(value, float) and not np.isfinite(value):
        name = "NaN" if np.isnan(value) else ("Infinity" if value > 0 else "-Infinity")
        return {"nonfinite": name}
    if isinstance(value, dict):
        return {key: semantic_json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [semantic_json(item) for item in value]
    return value


def select_representation(model_selections):
    """Compare all twelve tuning groups per representation; exact tie keeps A."""
    expected = {f"{name}-{family}" for name in ("A", "B") for family in range(3)}
    if set(model_selections) != expected or any(len(row["metrics"]) != 4 for row in model_selections.values()):
        raise ValueError("complete_tuning_coverage_required")
    summaries = {}
    for name in ("A", "B"):
        rows = [row for family in range(3) for row in model_selections[f"{name}-{family}"]["metrics"]]
        if any(row["recall"] is None or row["false_intervention_per1000"] is None for row in rows):
            raise ValueError("tuning_denominator_missing")
        summaries[name] = dict(
            feasible=all(row["inconvenience_passed"] for row in rows),
            macro_recall=float(np.mean([row["recall"] for row in rows])),
            worst_false_intervention_per1000=max(row["false_intervention_per1000"] for row in rows),
        )

    def key(name):
        row = summaries[name]
        return (row["feasible"], row["macro_recall"], -row["worst_false_intervention_per1000"], name == "A")

    return dict(
        selected=max(("A", "B"), key=key),
        representations=summaries,
        source="all twelve tuning groups per representation; no audit or best-seed selection",
    )


def verify_stage(output, stage):
    """Verify saved dependencies before loading their arrays or native models."""
    directory = (Path(output) / stage).resolve()
    manifest = read_json(directory / "manifest.json")
    for name, expected in manifest["files"].items():
        path = (directory / name).resolve()
        if not path.is_relative_to(directory) or digest(path) != expected:
            raise ValueError("stage_dependency_mismatch")
    return manifest["files"]


def load_arrays(path, protocol):
    with np.load(path, allow_pickle=False) as archive:
        data = {name: archive[name] for name in archive.files}
    n = protocol["rows_per_group"]
    for name, array in data.items():
        expected_shape = (n, 27) if name == "X" else (n, 179) if name == "X_prefix179" else (n,)
        if array.shape != expected_shape or array.dtype.hasobject:
            raise ValueError(f"misaligned_or_unsafe_array:{name}")
    if data["X"].shape != (n, 27) or data["X_prefix179"].shape != (n, 179):
        raise ValueError("representation_shape_mismatch")
    if not np.array_equal(data["X"], data["X_prefix179"][:, :27], equal_nan=True):
        raise ValueError("aggregate_prefix_parity_failed")
    if np.isinf(data["X_prefix179"]).any() or not np.isin(data["observed"], [-1, 0, 1]).all():
        raise ValueError("invalid_features_or_observed_labels")
    return data


def _learner(protocol, factory):
    if factory is None:
        from xgboost import XGBClassifier

        factory = XGBClassifier
    return factory(**protocol["xgboost"])


def _scores(model, x):
    result = np.asarray(model.predict_proba(x))
    if result.shape != (len(x), 2) or not np.isfinite(result).all() or ((result < 0) | (result > 1)).any():
        raise ValueError("invalid_native_prediction")
    return result[:, 1]


def fit_stage(output, protocol, stage, factory):
    name = stage.removeprefix("fit-")
    if stage != f"fit-{name}" or name not in protocol["fit_schedule"]:
        raise ValueError("unregistered_fit_stage")
    representation, family_text = name.split("-")
    family = int(family_text)
    manifests = verify_stage(output, "train-data")
    column = protocol["representations"][representation]
    matrices, labels, inputs = [], [], []
    total_rows = 0
    for stress in protocol["train_stress"]:
        path = output / "train-data" / f"{family}-{stress}.npz"
        if path.name not in manifests:
            raise ValueError("unregistered_training_array")
        data = load_arrays(path, protocol)
        mask = data["observed"] != -1
        matrices.append(data[column][mask])
        labels.append(data["observed"][mask])
        total_rows += len(mask)
        inputs.append(dict(path=f"train-data/{path.name}", sha256=manifests[path.name]))
    x, y = np.concatenate(matrices), np.concatenate(labels)
    if len(np.unique(y)) != 2:
        raise ValueError("both_observed_classes_required")
    target = output / stage
    model = _learner(protocol, factory)
    checkpoint = dict(
        event="fit_about_to_start",
        at_utc=datetime.now(timezone.utc).isoformat(),
        stage=stage,
        fit_rows=len(y),
        dropped_unobserved_rows=total_rows - len(y),
        feature_count=x.shape[1],
        input_arrays=inputs,
        registered_params=protocol["xgboost"],
        actual_params_before_fit=semantic_json(model.get_params()),
        learner_class=f"{type(model).__module__}.{type(model).__name__}",
    )
    save_json(target / "fit-start.json", checkpoint)
    print(json.dumps(dict(fit_about_to_start=stage, rows=len(y), features=x.shape[1])), flush=True)
    started = time.monotonic()
    model.fit(x, y)
    elapsed = time.monotonic() - started
    model_path = target / "model.ubj"
    model.save_model(model_path)
    probe = x[:256]
    expected = _scores(model, probe)
    loaded = _learner(protocol, factory)
    loaded.load_model(model_path)
    restored = _scores(loaded, probe)
    np.savez_compressed(target / "reload-parity.npz", before=expected, after=restored)
    if not np.array_equal(expected, restored):
        raise ValueError("native_reload_prediction_parity_failed")
    actual_config = json.loads(model.get_booster().save_config()) if hasattr(model, "get_booster") else None
    save_json(
        target / "model.json",
        dict(
            stage=stage,
            representation=representation,
            family=family,
            input_arrays=inputs,
            feature_names=list(FEATURE_NAMES if representation == "A" else PREFIX_FEATURE_NAMES),
            registered_params=protocol["xgboost"],
            actual_params=semantic_json(model.get_params()),
            actual_booster_config=actual_config,
            learner_class=f"{type(model).__module__}.{type(model).__name__}",
            fit_rows=len(y),
            dropped_unobserved_rows=total_rows - len(y),
            fit_seconds=elapsed,
            observed_negative_rows=int((y == 0).sum()),
            observed_positive_rows=int((y == 1).sum()),
            reload_prediction_exact_parity=True,
            reload_probe_rows=len(probe),
            model_sha256=digest(model_path),
        ),
    )
    print(json.dumps(dict(fit_complete=stage, rows=len(y), elapsed_seconds=elapsed)), flush=True)
    return True


def _load_models(output, protocol, family, factory):
    models = {}
    for representation in ("A", "B"):
        stage = f"fit-{representation}-{family}"
        files = verify_stage(output, stage)
        if not {"model.json", "model.ubj"}.issubset(files):
            raise ValueError("registered_native_model_required")
        metadata = read_json(output / stage / "model.json")
        if metadata["registered_params"] != protocol["xgboost"] or not metadata["reload_prediction_exact_parity"]:
            raise ValueError("frozen_model_contract_mismatch")
        if metadata["model_sha256"] != files["model.ubj"]:
            raise ValueError("model_hash_mismatch")
        model = _learner(protocol, factory)
        model.load_model(output / stage / "model.ubj")
        models[representation] = model
    return models


def _save_group(target, name, data, metadata, predictions):
    np.savez_compressed(target / f"{name}.npz", **data, **predictions)
    save_json(target / f"{name}.json", metadata)
    return dict(arrays=f"{name}.npz", metadata=f"{name}.json")


def tuning_stage(output, protocol, factory, generate):
    target = output / "tuning"
    selections, saved_groups = {}, []
    for family in range(3):
        models = _load_models(output, protocol, family, factory)
        groups, scores, descriptions = [], {name: [] for name in models}, []
        for stress in protocol["tuning_stress"]:
            for prevalence in protocol["prevalence"]:
                data, metadata = generate(protocol, "tuning", family, prevalence, stress)
                groups.append(data)
                descriptions.append(dict(family=family, stress=stress, prevalence=prevalence, metadata=metadata))
                for name, model in models.items():
                    scores[name].append(_scores(model, data[protocol["representations"][name]]))
        for name in models:
            # Existing choose is the registered 41-quantile algorithm; no policy search.
            selections[f"{name}-{family}"] = choose(groups, scores[name], [protocol["policies"]["model"]])
        for index, (data, description) in enumerate(zip(groups, descriptions, strict=True)):
            metadata = description.pop("metadata")
            name = f"{family}-{description['stress']}-{description['prevalence']:g}"
            predictions = {f"score_{name}": values[index] for name, values in scores.items()}
            result = {}
            for representation in models:
                config = selections[f"{representation}-{family}"]["config"]
                action = actions(data, config, scores[representation][index])
                predictions[f"action_{representation}"] = action
                result[representation] = metrics(data, action)
            rules_action = actions(data, protocol["policies"]["rules"])
            predictions["action_rules"] = rules_action
            result["rules"] = metrics(data, rules_action)
            files = _save_group(target, name, data, metadata, predictions)
            saved_groups.append(dict(**description, **files, metrics=result))
        print(json.dumps(dict(tuning_family_complete=family)), flush=True)
    selection = select_representation(selections)
    selection["models"] = selections
    selection["rules_config"] = protocol["policies"]["rules"]
    save_json(target / "selection.json", selection)
    save_json(target / "groups.json", dict(groups=saved_groups))
    return True


def audit_stage(output, protocol, factory, generate):
    files = verify_stage(output, "tuning")
    if "selection.json" not in files:
        raise ValueError("frozen_selection_required")
    selection_path = output / "tuning/selection.json"
    selection_hash = digest(selection_path)
    selection = read_json(selection_path)
    if set(selection["models"]) != set(protocol["fit_schedule"]) or selection["selected"] not in ("A", "B"):
        raise ValueError("frozen_selection_inconsistent")
    target = output / "audit"
    groups = []
    for family in range(3):
        models = _load_models(output, protocol, family, factory)
        for stress in protocol["audit_stress"]:
            for prevalence in protocol["prevalence"]:
                data, metadata = generate(protocol, "audit", family, prevalence, stress)
                predictions, results = {}, {}
                for representation, model in models.items():
                    score = _scores(model, data[protocol["representations"][representation]])
                    config = selection["models"][f"{representation}-{family}"]["config"]
                    action = actions(data, config, score)
                    predictions.update({f"score_{representation}": score, f"action_{representation}": action})
                    results[representation] = metrics(
                        data, action, require_quality=stress in protocol["required_stress"]
                    )
                rule_action = actions(data, selection["rules_config"])
                predictions["action_rules"] = rule_action
                results["rules"] = metrics(data, rule_action, require_quality=stress in protocol["required_stress"])
                name = f"{family}-{stress}-{prevalence:g}"
                paths = _save_group(target, name, data, metadata, predictions)
                groups.append(dict(family=family, stress=stress, prevalence=prevalence, **paths, metrics=results))
                print(json.dumps(dict(audit_group_complete=name)), flush=True)
    if digest(selection_path) != selection_hash:
        raise ValueError("selection_changed_during_audit")
    passed = {
        name: all(
            group["metrics"][name]["passed"] for group in groups if group["stress"] in protocol["required_stress"]
        )
        for name in ("A", "B", "rules")
    }
    save_json(target / "groups.json", dict(groups=groups))
    save_json(
        target / "result.json",
        dict(
            status="completed",
            selected=selection["selected"],
            selection_sha256=selection_hash,
            quality_gates_passed=passed,
            selected_quality_gates_passed=passed[selection["selected"]],
            group_count=len(groups),
            final_allowed=False,
            activation_allowed=False,
        ),
    )
    # A valid negative audit must still permit its descriptive report.
    return True


def _load_evaluation(path, protocol):
    required = (
        "y",
        "owner",
        "case",
        "scenario",
        "eligible",
        "response",
        "delay",
        "instruction",
        "position",
        "time_days",
        "funding",
        "score_A",
        "score_B",
        "action_A",
        "action_B",
        "action_rules",
    )
    # Compressed NPZ is lazy per member: do not inflate X179 during reporting.
    with np.load(path, allow_pickle=False) as archive:
        data = {name: archive[name] for name in required}
    for name, value in data.items():
        if value.shape != (protocol["rows_per_group"],) or value.dtype.hasobject:
            raise ValueError(f"evaluation_row_alignment_required:{name}")
    return data


def _save_bootstrap(target, name, result):
    raw = result.pop("draws")
    delta = result.pop("delta_draws")
    np.savez_compressed(
        target / f"bootstrap-{name}.npz",
        **{f"draws_{key}": value for key, value in raw.items()},
        delta_B_minus_A=delta,
        endpoint_names=np.array(result["endpoint_names"]),
    )
    result["raw_draws"] = f"bootstrap-{name}.npz"
    return result


def report_stage(output, protocol):
    from scripts.phase4.event_v2_reporting import aggregate_families, endpoint_table, owner_statistics, paired_bootstrap

    files = verify_stage(output, "audit")
    if not {"groups.json", "result.json"}.issubset(files):
        raise ValueError("complete_audit_required")
    groups = read_json(output / "audit/groups.json")["groups"]
    expected = {
        (family, stress, prevalence)
        for family in range(3)
        for stress in protocol["audit_stress"]
        for prevalence in protocol["prevalence"]
    }
    coverage = [(row["family"], row["stress"], row["prevalence"]) for row in groups]
    if len(coverage) != len(expected) or set(coverage) != expected:
        raise ValueError("complete_audit_coverage_required")
    target = output / "report"
    bootstrap_groups, tables, family_results, owner_weights = [], [], {}, {}
    for row in groups:
        for name in (row["arrays"], row["metadata"]):
            if name not in files:
                raise ValueError("unregistered_audit_input")
        data = _load_evaluation(output / "audit" / row["arrays"], protocol)
        metadata = read_json(output / "audit" / row["metadata"])
        family, stress, prevalence = row["family"], row["stress"], row["prevalence"]
        name = f"{family}-{stress}-{prevalence:g}"
        statistics, endpoint_tables = {}, {}
        for representation in ("A", "B", "rules"):
            action = data[f"action_{representation}"]
            statistics[representation] = owner_statistics(data, action, metadata)
            scores = data.get(f"score_{representation}")
            endpoint_tables[representation] = endpoint_table(data, action, metadata, scores)
        owners = statistics["A"]["owners"]
        if family not in owner_weights:
            rng = np.random.default_rng(np.random.SeedSequence([protocol["seeds"]["bootstrap"], family]))
            weights = rng.multinomial(
                len(owners), np.full(len(owners), 1 / len(owners)), size=protocol["intervals"]["draws"]
            )
            owner_weights[family] = (owners, weights)
            np.savez_compressed(target / f"owner-weights-{family}.npz", owners=owners, weights=weights)
        saved_owners, weights = owner_weights[family]
        if not np.array_equal(owners, saved_owners):
            raise ValueError("paired_stress_owner_alignment_required")
        result = paired_bootstrap(statistics, weights, level=protocol["intervals"]["level"])
        # Keep only compact ratio draws until three-family aggregation, never X matrices.
        family_results.setdefault((stress, prevalence), []).append((family, dict(result)))
        summary = _save_bootstrap(target, name, result)
        bootstrap_groups.append(dict(family=family, stress=stress, prevalence=prevalence, **summary))
        tables.append(dict(family=family, stress=stress, prevalence=prevalence, endpoints=endpoint_tables))
        print(json.dumps(dict(report_group_complete=name)), flush=True)
    macros = []
    for (stress, prevalence), rows in family_results.items():
        if {family for family, _ in rows} != {0, 1, 2}:
            raise ValueError("three_complete_families_required")
        macro = aggregate_families([result for _, result in sorted(rows)], level=protocol["intervals"]["level"])
        summary = _save_bootstrap(target, f"macro-{stress}-{prevalence:g}", macro)
        macros.append(dict(stress=stress, prevalence=prevalence, **summary))
    save_json(target / "endpoint-tables.json", dict(groups=tables))
    save_json(
        target / "intervals.json",
        dict(
            groups=bootstrap_groups,
            equal_family_macro=macros,
            level=protocol["intervals"]["level"],
            draws=protocol["intervals"]["draws"],
            seed=protocol["seeds"]["bootstrap"],
            family_seed_derivation="SeedSequence([bootstrap_seed, family]); common owner multiplicities across all paired groups",
            missing_denominator="null endpoint; invalid draw count; no zero replacement or family omission",
            descriptive_only=True,
        ),
    )
    audit = read_json(output / "audit/result.json")
    save_json(
        target / "result.json",
        dict(
            status="completed",
            audit=audit,
            old32=dict(
                status="not_applicable",
                reason="Current financial-event feature schemas do not implement the historical old32 contract; no legacy refit or reevaluation",
            ),
            final_allowed=False,
            activation_allowed=False,
            validated_30_day_bank_horizon=False,
            overall_phase4_quality_complete=False,
            limitations=[
                "Owner inconvenience is measured over 20 assessed instructions; primary approximately one day, S2 approximately two to six days; six warmup decisions excluded",
                "The 30-day feature lookback does not validate a 30-day banking evaluation horizon",
                "Unchanged numerical RP gates are point checks; passing them cannot establish overall Phase 4 quality completion",
                "Planned funding source is an owner-level schedule category before the inflow or after failed draw, not as-of available funding",
                "A/B differ in retained public recipient/device/outcome information; this is not an order-only causal ablation",
                "Bootstrap intervals are descriptive synthetic-world uncertainty; no real-bank effectiveness or automatic final access",
            ],
        ),
    )
    return True


def run_model_stage(output, protocol, stage, *, learner_factory=None, world_generator=None):
    """Dispatch only registered fit stages, tuning, audit, or report."""
    allowed = {f"fit-{name}" for name in protocol["fit_schedule"]} | {"tuning", "audit", "report"}
    if stage not in allowed:
        raise ValueError("unregistered_model_stage")
    output = Path(output)
    target = output / stage
    if target.exists() and any(target.iterdir()):
        raise ValueError("existing_stage_artifacts_preserved")
    target.mkdir(exist_ok=True)
    if stage.startswith("fit-"):
        return fit_stage(output, protocol, stage, learner_factory)
    if stage == "report":
        return report_stage(output, protocol)
    if world_generator is None:
        from scripts.phase4.event_v2_worker import generate

        world_generator = generate
    if stage == "tuning":
        return tuning_stage(output, protocol, learner_factory, world_generator)
    if stage == "audit":
        return audit_stage(output, protocol, learner_factory, world_generator)
    raise ValueError("unregistered_model_stage")
