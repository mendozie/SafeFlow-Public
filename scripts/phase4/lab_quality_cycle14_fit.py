"""Six bounded attempts, independent cycle14 arms, and frozen-score evaluation."""

import argparse
import gc
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.metrics import roc_auc_score
from sklearn.pipeline import Pipeline
from xgboost import XGBClassifier

from safeflow.experiment import digest, write_json
from safeflow.research_selection import choose_grouped_operating_point
from scripts.phase4.lab_quality_cycle5 import read_json
from scripts.phase4.lab_quality_cycle5_fit import _evaluate, _part, _scored, _versions
from scripts.phase4.lab_quality_cycle11_heads import GlobalContextHeadsClassifier
from scripts.phase4.lab_quality_cycle14 import (
    parent_rows,
    public_inputs,
    robust_group_weights,
    temporal_case_split,
    verify_preparation,
)
from scripts.phase4.lab_quality_cycle14_pauc import LinearTailClassifier
from scripts.phase4.lab_quality_cycle14_sequence import SEQUENCE_FEATURE_NAMES
from scripts.phase4.lab_quality_instruction import make_instruction_world, project_instruction_observations


def data_root(output, record, name, world, *, training=False):
    if name == "sequence_xgb":
        return Path(output) / "C/worlds" / world
    if name == "observation_mixture_xgb" and training:
        return Path(output) / "A/worlds" / world
    return Path(record["parent"]) / "worlds" / world


def training(output, record, protocol, name):
    lists = {key: [] for key in ("X", "labels", "worlds", "datasets", "cases", "events", "times")}
    for world in protocol["training_worlds"]:
        root = data_root(output, record, name, world, training=True)
        for row in read_json(root / "datasets.json"):
            if digest(root / row["matrix"]) != row["matrix_sha256"]:
                raise ValueError("training matrix changed")
            with np.load(root / row["matrix"], allow_pickle=False) as saved:
                m = saved["part"] == "train"
                lists["X"].append(saved["X"][m])
                lists["labels"].append(saved["observed_labels"][m])
                lists["cases"].append(saved["case_ids"][m])
                lists["events"].append(saved["event_ids"][m])
                count = int(m.sum())
            metadata = Path(output) / "A/worlds" / world / "matrices" / (row["dataset_id"] + ".npz")
            with np.load(metadata, allow_pickle=False) as saved:
                lists["times"].append(saved["times"][m])
            lists["worlds"].append(np.repeat(world, count))
            lists["datasets"].append(np.repeat(row["dataset_id"], count))
    result = {key: np.concatenate(values) for key, values in lists.items()}
    if len(result["labels"]) != 539970 or set(result["labels"].tolist()) != {0, 1}:
        raise ValueError("frozen train rows or classes differ")
    result["weights"] = np.full(len(result["labels"]), 0.2)
    return result


def freeze_fit(output):
    record, protocol = verify_preparation(output)
    target = Path(output) / "fit-preregistration.json"
    if target.exists() or (Path(output) / "candidates").exists():
        raise ValueError("fit already registered/attempted")
    write_json(
        target,
        {
            "protocol_sha256": record["protocol_sha256"],
            "preparation_sha256": digest(Path(output) / "preparation.json"),
            "versions": _versions(),
            "candidates": protocol["candidates"],
            "recipe": protocol["recipes"],
        },
    )


def verify_fit(output):
    record, protocol = verify_preparation(output)
    # Parent indexes are pinned by registration; bind their actual matrices too
    # at selection/pilot consumption, not only while scoring a fresh model.
    for world in protocol["worlds"]:
        parent_rows(record, world)
    frozen = read_json(Path(output) / "fit-preregistration.json")
    if (
        frozen["protocol_sha256"] != record["protocol_sha256"]
        or frozen["preparation_sha256"] != digest(Path(output) / "preparation.json")
        or frozen["versions"] != _versions()
        or frozen["recipe"] != protocol["recipes"]
        or frozen["candidates"] != protocol["candidates"]
    ):
        raise ValueError("cycle14 fit registration changed")
    return record, protocol, frozen


def control(output, record, name, world, model):
    root = data_root(output, record, name, world)
    rows = read_json(root / "datasets.json")
    for row in rows:
        if digest(root / row["matrix"]) != row["matrix_sha256"]:
            raise ValueError("control matrix changed")
    values = _part(root, rows, "stress" if world == "single_use_recipients" else "validation")
    return _scored(model, values)


def fit_one(output, name):
    output = Path(output)
    record, protocol, frozen = verify_fit(output)
    if name not in protocol["candidates"]:
        raise ValueError("unregistered candidate")
    directory = output / "candidates" / name
    if directory.exists():
        raise ValueError("candidate already attempted")
    directory.mkdir(parents=True)
    status = {"candidate_id": name, "fit_attempted": False, "status": "preparing"}
    write_json(directory / "state.json", status)
    data = training(output, record, protocol, name)
    weights, mask = data["weights"], np.ones(len(data["labels"]), bool)
    width = data["X"].shape[1]
    metadata = {}
    if name in ("weighting_pilot_xgb", "robust_weights_xgb"):
        early, late, partition = temporal_case_split(
            data["datasets"], data["cases"], data["times"], protocol["pilot_fraction"]
        )
        metadata["inner_split"] = partition
        if name == "weighting_pilot_xgb":
            mask = early
        else:
            pilot_dir = output / "candidates/weighting_pilot_xgb"
            checked_manifest(output, "weighting_pilot_xgb", record, protocol, fresh=True)
            with np.load(pilot_dir / "pilot-controls.npz", allow_pickle=False) as saved:
                for key in ("events", "cases", "datasets", "worlds"):
                    if not np.array_equal(saved[key], data[key][late]):
                        raise ValueError("pilot heldout pairing differs")
                scores = np.full(len(weights), np.nan)
                scores[late] = saved["scores"]
            statuses = data["X"][:, 85:91]
            if not np.isin(statuses, (0, 1)).all() or not np.all(statuses.sum(axis=1) == 1):
                raise ValueError("public source statuses invalid")
            try:
                weights, audit = robust_group_weights(
                    data["worlds"],
                    statuses.argmax(axis=1),
                    data["labels"],
                    scores,
                    late,
                    minimum=protocol["minimum_group_class_count"],
                )
            except ValueError as exc:
                status.update(status="not_applicable", reason=str(exc))
                write_json(directory / "state.json", status)
                return status
            if not audit["changed"] or not audit["hard_group_mass_increased"]:
                status.update(status="not_applicable", reason="no increased hard-group mass after normalization")
                write_json(directory / "state.json", status)
                return status
            totals = {}
            for ds, eid, weight in zip(data["datasets"], data["events"], weights, strict=True):
                key = str(ds) + "|" + str(eid)
                totals[key] = totals.get(key, 0.0) + float(weight)
            audit["original_event_mass"] = {
                "min": min(totals.values()),
                "max": max(totals.values()),
                "mean": float(np.mean(list(totals.values()))),
                "count": len(totals),
            }
            metadata["weighting"] = audit
            np.savez_compressed(
                directory / "training-weights.npz",
                weights=weights,
                **{k: data[k] for k in ("worlds", "events", "datasets")},
            )
            metadata["weights_sha256"] = digest(directory / "training-weights.npz")
    if name == "sequence_xgb":
        known_fraction = float(np.any(data["X"][:, 101:105] == 0, axis=1).mean())
        metadata["train_fraction_with_any_history"] = known_fraction
        metadata["sequence_state_sha256"] = digest(output / "C/sequence-state.json")
        if known_fraction < protocol["sequence_minimum_known_fraction"]:
            status.update(status="not_applicable", reason="insufficient prepayment sequence history")
            write_json(directory / "state.json", status)
            return status
    if name.startswith("linear_"):
        model = Pipeline(
            [
                (
                    "classifier",
                    LinearTailClassifier(
                        objective="pauc" if name == "linear_pauc" else "logistic", **protocol["recipes"]["linear"]
                    ),
                )
            ]
        )
        fit_key = "classifier__sample_weight"
    else:
        model = Pipeline(
            [
                (
                    "heads",
                    GlobalContextHeadsClassifier(XGBClassifier(**protocol["recipes"]["xgb"], missing=np.nan), width),
                )
            ]
        )
        fit_key = "heads__sample_weight"
        if any(
            not np.any(mask & (data["X"][:, 61] == confirmed) & (data["labels"] == label))
            for confirmed in (0, 1)
            for label in (0, 1)
        ):
            status.update(status="not_applicable", reason="inner training head lacks an observed class")
            write_json(directory / "state.json", status)
            return status
    status.update(
        fit_attempted=True, status="fit_started", inner_classifier_limit=1 if name.startswith("linear_") else 2
    )
    write_json(directory / "state.json", status)
    model.fit(data["X"][mask], data["labels"][mask], **{fit_key: weights[mask]})
    joblib.dump(model, directory / "pipeline.joblib")
    manifest = {
        "candidate_id": name,
        "hypothesis": protocol["candidates"][name]["hypothesis"],
        "role": protocol["candidates"][name]["role"],
        "metadata": metadata,
        "train_rows": int(mask.sum()),
        "weight_sum": float(weights[mask].sum()),
        "feature_names": record["feature_names"] + (list(SEQUENCE_FEATURE_NAMES) if name == "sequence_xgb" else []),
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "versions": frozen["versions"],
        "registration_sha256": digest(output / "registration.json"),
        "fit_preregistration_sha256": digest(output / "fit-preregistration.json"),
        "protocol_sha256": record["protocol_sha256"],
    }
    if name == "weighting_pilot_xgb":
        scores = model.predict_proba(data["X"][late])[:, 1]
        np.savez_compressed(
            directory / "pilot-controls.npz",
            scores=scores,
            **{key: data[key][late] for key in ("events", "cases", "datasets", "worlds")},
        )
        manifest["controls_sha256"] = digest(directory / "pilot-controls.npz")
        manifest["inner_heldout_rows"] = int(late.sum())
    else:
        del data, weights, mask
        gc.collect()
        controls = {world: control(output, record, name, world, model) for world in protocol["worlds"]}
        nominal = controls["nominal"]
        choice = choose_grouped_operating_point(
            nominal["labels"].tolist(),
            nominal["scores"].tolist(),
            nominal["groups"].tolist(),
            max_fpr=0.005,
            min_precision=0.5,
        )
        evaluation = {world: _evaluate(choice, values) for world, values in controls.items()}
        for world, values in controls.items():
            for group, metrics in evaluation[world]["by_group"].items():
                m = values["groups"] == group
                metrics["standardized_pauc_0_005"] = float(
                    roc_auc_score(values["truth"][m], values["scores"][m], max_fpr=0.005)
                )
        np.savez_compressed(
            directory / "validation-controls.npz",
            **{f"{world}_{key}": value for world, values in controls.items() for key, value in values.items()},
        )
        manifest.update(
            controls_sha256=digest(directory / "validation-controls.npz"),
            selection=choice,
            evaluation=evaluation,
            globally_eligible=all(evaluation[w]["all_groups_passed"] for w in protocol["required_worlds"]),
        )
    write_json(directory / "manifest.json", manifest)
    status.update(status="complete")
    write_json(directory / "state.json", status)
    return {"candidate": name, "status": "complete", "globally_eligible": manifest.get("globally_eligible", False)}


def reload_candidate(output, name):
    output = Path(output)
    record, protocol, _ = verify_fit(output)
    directory = output / "candidates" / name
    state = read_json(directory / "state.json")
    if state["status"] == "not_applicable":
        return state
    manifest = checked_manifest(output, name, record, protocol)
    model = joblib.load(directory / "pipeline.joblib")
    parity = {}
    if name == "weighting_pilot_xgb":
        data = training(output, record, protocol, name)
        _, late, _ = temporal_case_split(data["datasets"], data["cases"], data["times"], protocol["pilot_fraction"])
        with np.load(directory / "pilot-controls.npz", allow_pickle=False) as saved:
            for key in ("events", "cases", "datasets", "worlds"):
                if not np.array_equal(saved[key], data[key][late]):
                    raise ValueError("pilot heldout pairing differs")
            actual = model.predict_proba(data["X"][late])[:, 1]
            if digest(directory / "pilot-controls.npz") != manifest["controls_sha256"] or not np.array_equal(
                actual, saved["scores"]
            ):
                raise ValueError("pilot reload mismatch")
            parity["inner_heldout"] = len(actual)
    else:
        if digest(directory / "validation-controls.npz") != manifest["controls_sha256"]:
            raise ValueError("saved scores changed")
        with np.load(directory / "validation-controls.npz", allow_pickle=False) as saved:
            for world in protocol["worlds"]:
                actual = control(output, record, name, world, model)
                for key, values in actual.items():
                    if not np.array_equal(values, saved[f"{world}_{key}"]):
                        raise ValueError(f"reload parity failed: {world}:{key}")
                parity[world] = len(actual["scores"])
    if name != "weighting_pilot_xgb":
        checked_evaluation(directory, manifest, protocol)
    result = {"verified": True, "manifest_sha256": digest(directory / "manifest.json"), "parity_rows": parity}
    write_json(directory / "fresh-reload.json", result)
    return result


def select(output):
    output = Path(output)
    record, protocol, _ = verify_fit(output)
    candidates = {}
    for name, entry in protocol["candidates"].items():
        directory = output / "candidates" / name
        state = (
            read_json(directory / "state.json")
            if directory.exists()
            else {"status": "not_run_dependency", "fit_attempted": False}
        )
        if state["status"] != "complete":
            candidates[name] = state
            continue
        manifest = checked_manifest(output, name, record, protocol, fresh=True)
        if entry["role"] == "pilot":
            candidates[name] = {"status": "complete", "role": "pilot", "eligible": False}
            continue
        evaluation = checked_evaluation(directory, manifest, protocol)
        required = [g for w in protocol["required_worlds"] for g in evaluation[w]["by_group"].values()]
        if len(required) != 32:
            raise ValueError("required development gate must contain 32 groups")
        candidates[name] = {
            "status": "complete",
            "role": entry["role"],
            "eligible": bool(entry["role"] == "candidate" and all(g["passed"] for g in required)),
            "groups_passed": sum(g["passed"] for g in required),
            "groups_total": len(required),
            "nominal_min_recall": min(g["recall"] for g in evaluation["nominal"]["by_group"].values()),
            "required_min_recall": min(g["recall"] for g in required),
            "threshold": manifest["selection"]["threshold"],
            "manifest_sha256": digest(directory / "manifest.json"),
        }
    selected = next((name for name in protocol["selection_order"] if candidates[name].get("eligible")), None)
    result = {
        "candidates": candidates,
        "development_selected": selected,
        "sensitivity_required": selected is not None,
        "final_generation_authorized": False,
        "bank_activation_allowed": False,
        "protocol_sha256": record["protocol_sha256"],
    }
    write_json(output / "selection.json", result)
    return result


def checked_manifest(output, name, record, protocol, *, fresh=False):
    """Bind every consuming stage to the preregistration and exact saved evidence."""
    output = Path(output)
    directory = output / "candidates" / name
    entry = protocol["candidates"][name]
    manifest = read_json(directory / "manifest.json")
    expected = {
        "candidate_id": name,
        "role": entry["role"],
        "hypothesis": entry["hypothesis"],
        "protocol_sha256": record["protocol_sha256"],
        "registration_sha256": digest(output / "registration.json"),
        "fit_preregistration_sha256": digest(output / "fit-preregistration.json"),
        "versions": read_json(output / "fit-preregistration.json")["versions"],
        "feature_names": record["feature_names"] + (list(SEQUENCE_FEATURE_NAMES) if name == "sequence_xgb" else []),
    }
    if read_json(directory / "state.json")["status"] != "complete" or any(
        manifest.get(key) != value for key, value in expected.items()
    ):
        raise ValueError("candidate manifest provenance differs")
    controls = "pilot-controls.npz" if entry["role"] == "pilot" else "validation-controls.npz"
    for filename, field in (("pipeline.joblib", "pipeline_sha256"), (controls, "controls_sha256")):
        if digest(directory / filename) != manifest[field]:
            raise ValueError("candidate saved evidence changed: " + filename)
    metadata = manifest.get("metadata", {})
    if "weights_sha256" in metadata and digest(directory / "training-weights.npz") != metadata["weights_sha256"]:
        raise ValueError("training weight evidence changed")
    if (
        "sequence_state_sha256" in metadata
        and digest(output / "C/sequence-state.json") != metadata["sequence_state_sha256"]
    ):
        raise ValueError("sequence state evidence changed")
    if fresh:
        reload = read_json(directory / "fresh-reload.json")
        if reload.get("verified") is not True or reload.get("manifest_sha256") != digest(directory / "manifest.json"):
            raise ValueError("candidate not freshly verified")
    return manifest


def checked_evaluation(directory, manifest, protocol):
    """Recompute threshold selection and gates from the hashed, reload-verified scores."""
    path = Path(directory) / "validation-controls.npz"
    if digest(path) != manifest["controls_sha256"]:
        raise ValueError("saved controls changed")
    with np.load(path, allow_pickle=False) as saved:
        controls = {
            world: {
                key: saved[f"{world}_{key}"] for key in ("scores", "labels", "truth", "groups", "event_ids", "case_ids")
            }
            for world in protocol["worlds"]
        }
    nominal = controls["nominal"]
    choice = choose_grouped_operating_point(
        nominal["labels"].tolist(),
        nominal["scores"].tolist(),
        nominal["groups"].tolist(),
        max_fpr=0.005,
        min_precision=0.5,
    )
    if choice != manifest["selection"]:
        raise ValueError("saved nominal threshold selection differs")
    result = {world: _evaluate(choice, values) for world, values in controls.items()}
    for world, evaluation in result.items():
        original = manifest["evaluation"][world]
        if evaluation["all_groups_passed"] != original["all_groups_passed"] or set(evaluation["by_group"]) != set(
            original["by_group"]
        ):
            raise ValueError("saved gate evaluation differs")
        for group, metrics in evaluation["by_group"].items():
            if any(original["by_group"][group].get(k) != v for k, v in metrics.items()):
                raise ValueError("saved group gate differs")
    return result


def sensitivity_matrix(parent, observations, sequence=None):
    parent, observations = np.asarray(parent), np.asarray(observations)
    if parent.ndim != 2 or parent.shape[1] != 97 or observations.shape != (len(parent), 12):
        raise ValueError("paired parent97 and instruction12 required")
    parts = [parent[:, :85], observations]
    if sequence is not None:
        sequence = np.asarray(sequence)
        if sequence.shape != (len(parent), 8):
            raise ValueError("frozen sequence8 required")
        parts.append(sequence)
    result = np.column_stack(parts)
    if np.isinf(result).any():
        raise ValueError("infinite sensitivity input")
    return result


def sensitivity_passes(name, cells, worlds, evaluations):
    working = [cell["name"] for cell in cells if cell["role"] == "working"]
    return bool(working) and all(
        evaluations[cell][world]["candidates"][name]["all_groups_passed"] for cell in working for world in worlds
    )


def run_sensitivity(output):
    """No fits: paired instruction perturbations at each candidate's frozen threshold."""
    output = Path(output)
    record, protocol, _ = verify_fit(output)
    if (output / "sensitivity.json").exists() or (output / "sensitivity").exists():
        raise ValueError("sensitivity already attempted")
    selection = select(output)
    names = [name for name in protocol["selection_order"] if selection["candidates"][name].get("eligible")]
    result = {
        "status": "not_required_no_full32_candidate",
        "protocol_sha256": record["protocol_sha256"],
        "sensitivity_selected": None,
        "final_generation_authorized": False,
        "bank_activation_allowed": False,
        "thresholds_unchanged": True,
        "candidates": {},
    }
    if not names:
        write_json(output / "sensitivity.json", result)
        return result
    cells, worlds = protocol["sensitivity_cells"], protocol["required_worlds"]
    if (
        len(cells) != 15
        or sum(c["role"] == "working" for c in cells) != 12
        or len(worlds) != 6
        or len(set(worlds)) != 6
    ):
        raise ValueError("expected frozen 15 cells, 12 working, six worlds")
    if len({c["name"] for c in cells}) != 15:
        raise ValueError("duplicate sensitivity cell")
    directory = output / "sensitivity"
    directory.mkdir()
    manifests = {name: checked_manifest(output, name, record, protocol, fresh=True) for name in names}
    models = {name: joblib.load(output / "candidates" / name / "pipeline.joblib") for name in names}
    evaluations, evidence = {cell["name"]: {} for cell in cells}, []
    for world in worlds:
        chunks = {cell["name"]: {name: [] for name in names} for cell in cells}
        identities = {key: [] for key in ("labels", "truth", "groups", "event_ids", "case_ids")}
        for row in parent_rows(record, world):
            loaded = public_inputs(record, world, row)
            parent_path = Path(record["parent"]) / "worlds" / world / row["matrix"]
            with np.load(parent_path, allow_pickle=False) as saved:
                mask = saved["part"] == ("stress" if world == "single_use_recipients" else "validation")
                base = saved["X"][mask]
                for key, source in (
                    ("labels", "observed_labels"),
                    ("truth", "is_fraud"),
                    ("event_ids", "event_ids"),
                    ("case_ids", "case_ids"),
                ):
                    identities[key].append(saved[source][mask])
                identities["groups"].append(np.repeat(row["dataset_id"], int(mask.sum())))
                with np.load(loaded["source85"], allow_pickle=False) as source:
                    if not np.array_equal(source["event_ids"], saved["event_ids"]) or not np.array_equal(
                        source["X"][mask], base[:, :85], equal_nan=True
                    ):
                        raise ValueError("sensitivity source85 pairing differs")
            sequence = None
            sequence_sha = None
            if "sequence_xgb" in names:
                croot = output / "C/worlds" / world
                crow = next(r for r in read_json(croot / "datasets.json") if r["dataset_id"] == row["dataset_id"])
                sequence_sha = digest(croot / crow["matrix"])
                if sequence_sha != crow["matrix_sha256"]:
                    raise ValueError("frozen sequence matrix changed")
                with np.load(croot / crow["matrix"], allow_pickle=False) as saved:
                    if not np.array_equal(saved["event_ids"][mask], identities["event_ids"][-1]) or not np.array_equal(
                        saved["X"][mask, :97], base, equal_nan=True
                    ):
                        raise ValueError("frozen sequence pairing differs")
                    sequence = saved["X"][mask, 97:]
            for cell in cells:
                journal, _ = make_instruction_world(
                    loaded["events"],
                    loaded["case_ids"],
                    loaded["plans"],
                    loaded["world"],
                    **{**protocol["instruction_world"], **cell["overrides"]},
                )
                observations = project_instruction_observations(loaded["events"], journal)[mask]
                matrix = sensitivity_matrix(base, observations)
                for name, model in models.items():
                    x = sensitivity_matrix(base, observations, sequence) if name == "sequence_xgb" else matrix
                    scores = np.asarray(model.predict_proba(x)[:, 1], dtype=float)
                    if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
                        raise ValueError("invalid sensitivity scores")
                    chunks[cell["name"]][name].append(scores)
                evidence.append(
                    {
                        "world": world,
                        "dataset_id": row["dataset_id"],
                        "cell": cell["name"],
                        "parent_matrix_sha256": row["matrix_sha256"],
                        "source85_sha256": digest(loaded["source85"]),
                        "sequence_matrix_sha256": sequence_sha,
                        "public_journal_sha256": hashlib.sha256(
                            json.dumps(journal, sort_keys=True, separators=(",", ":")).encode()
                        ).hexdigest(),
                    }
                )
            del loaded, base, sequence
            gc.collect()
        common = {key: np.concatenate(parts) for key, parts in identities.items()}
        for name in names:
            with np.load(output / "candidates" / name / "validation-controls.npz", allow_pickle=False) as saved:
                if any(not np.array_equal(values, saved[f"{world}_{key}"]) for key, values in common.items()):
                    raise ValueError("sensitivity controls identity mismatch")
        for cell in cells:
            bundle, by_candidate = dict(common), {}
            for name in names:
                scores = np.concatenate(chunks[cell["name"]][name])
                bundle[name + "_scores"] = scores
                by_candidate[name] = _evaluate(manifests[name]["selection"], {**common, "scores": scores})
            path = directory / f"{cell['name']}--{world}.npz"
            np.savez_compressed(path, **bundle)
            evaluations[cell["name"]][world] = {"candidates": by_candidate, "scores_sha256": digest(path)}
        write_json(
            directory / "progress.json", {"last_world": world, "worlds_finished": list(evaluations[cells[0]["name"]])}
        )
        print(json.dumps({"sensitivity_world": world, "cells": len(cells)}), flush=True)
        del chunks, common
        gc.collect()
    for name in names:
        group_counts = [
            sum(len(evaluations[c["name"]][w]["candidates"][name]["by_group"]) for w in worlds) for c in cells
        ]
        if any(count != 32 for count in group_counts):
            raise ValueError("sensitivity requires 32 groups per cell")
        result["candidates"][name] = {
            "all_working_cells_passed": sensitivity_passes(name, cells, worlds, evaluations),
            "threshold": manifests[name]["selection"]["threshold"],
            "manifest_sha256": digest(output / "candidates" / name / "manifest.json"),
        }
    result.update(
        status="complete",
        evaluations=evaluations,
        projection_evidence=evidence,
        working_cells=[cell["name"] for cell in cells if cell["role"] == "working"],
        sensitivity_selected=next(
            (name for name in names if result["candidates"][name]["all_working_cells_passed"]), None
        ),
    )
    write_json(output / "sensitivity.json", result)
    return {k: v for k, v in result.items() if k not in ("evaluations", "projection_evidence")}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--freeze", type=Path)
    parser.add_argument("--fit", nargs=2)
    parser.add_argument("--reload", nargs=2)
    parser.add_argument("--select", type=Path)
    parser.add_argument("--sensitivity", type=Path)
    args = parser.parse_args()
    if args.freeze:
        freeze_fit(args.freeze)
    elif args.fit:
        print(fit_one(Path(args.fit[0]), args.fit[1]))
    elif args.reload:
        print(reload_candidate(Path(args.reload[0]), args.reload[1]))
    elif args.select:
        print(select(args.select))
    elif args.sensitivity:
        print(run_sensitivity(args.sensitivity))


if __name__ == "__main__":
    main()
