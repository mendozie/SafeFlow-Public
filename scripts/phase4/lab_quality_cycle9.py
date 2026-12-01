"""One train-only tail-pair ranking comparison on frozen public matrices."""

import argparse
import json
import shutil
from pathlib import Path

import joblib
import numpy as np
from scipy.special import expit

from safeflow.experiment import digest, write_json
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle5_fit import _part, _versions
from scripts.phase4.lab_quality_cycle6 import stack_augmented_training
from scripts.phase4.lab_quality_cycle7 import PROTOCOL as CYCLE7_PROTOCOL
from scripts.phase4.lab_quality_cycle7_fit import verify_fit_freeze as verify_cycle7_fit_freeze
from scripts.phase4.lab_quality_tail_pairs import build_tail_pairs

PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle9.json"
CYCLE8_PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle8.json"
SOURCE_FILES = (
    "scripts/phase4/lab_quality_cycle9.py",
    "scripts/phase4/lab_quality_cycle9_fit.py",
    "scripts/phase4/lab_quality_cycle9_supervise.py",
    "scripts/phase4/test_lab_quality_cycle9.py",
    "scripts/phase4/lab_quality_tail_pairs.py",
    "scripts/phase4/test_lab_quality_tail_pairs.py",
    "scripts/phase4/lab_quality_cycle7_fit.py",
    "scripts/phase4/lab_quality_cycle7.py",
    "scripts/phase4/lab_quality_cycle6.py",
    "scripts/phase4/issue9_supervisor.py",
)


def raw_to_unit_scores(raw):
    values = np.asarray(raw, dtype=np.float64)
    if values.ndim != 1 or not len(values) or not np.isfinite(values).all():
        raise ValueError("finite nonempty one-dimensional raw ranking scores required")
    transformed = np.asarray(expit(values), dtype=np.float64)
    if (not np.isfinite(transformed).all()
            or np.unique(values).size != np.unique(transformed).size):
        raise ValueError("distinct raw ranking scores collide after fixed sigmoid")
    return transformed


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCE_FILES}


def _check_protocol(protocol):
    pair = protocol["pair_mining"]
    candidate = protocol["candidate"]
    if (protocol["status"] != "prefit_frozen_before_preparation"
            or protocol["maximum_new_fit_attempts"] != 1
            or not protocol["resources_from_cycle5"]
            or protocol["training_worlds"] != [
                "nominal", "increased_mixed_use", "quarter_manager_device_rotation",
                "delayed_noisy_reports", "more_stolen_keys",
            ]
            or pair["hard_negative_fraction_per_world_dataset"] != 0.005
            or pair["hard_negatives_per_observed_positive"] != 8
            or pair["uniform_nonhard_negatives_per_observed_positive"] != 2
            or pair["seed"] != 9109
            or pair["positive_version_pair_mass"] != 0.2
            or pair["pair_weight"] != 0.02
            or candidate["name"] != "tail_pairlogit_85_catboost"
            or candidate["family"] != "catboost_ranker"):
        raise ValueError("cycle9 fixed pair/model schedule changed")
    expected = {
        "iterations": 500, "depth": 6, "learning_rate": 0.05,
        "l2_leaf_reg": 5.0, "loss_function": "PairLogit", "thread_count": 4,
        "random_seed": 42, "verbose": False, "allow_writing_files": False,
    }
    if candidate["parameters"] != expected:
        raise ValueError("cycle9 PairLogit parameters changed")


def _parents(cycle7, cycle8, protocol):
    cycle7 = Path(cycle7).resolve()
    cycle8 = Path(cycle8).resolve()
    frozen7, index7, fit7 = verify_cycle7_fit_freeze(cycle7)
    source = protocol["source"]
    actual = {
        "cycle7_protocol_sha256": digest(CYCLE7_PROTOCOL),
        "cycle7_preregistration_sha256": digest(cycle7 / "preregistration.json"),
        "cycle7_fit_preregistration_sha256": digest(cycle7 / "fit-preregistration.json"),
        "cycle7_worlds_index_sha256": digest(cycle7 / "worlds-index.json"),
        "cycle7_selection_sha256": digest(cycle7 / "selection.json"),
        "cycle7_catboost_manifest_sha256": digest(
            cycle7 / "candidates/density_85_catboost/manifest.json"),
        "cycle7_catboost_resource_report_sha256": digest(
            cycle7 / "resources-fit-density_85_catboost.json"),
        "cycle8_protocol_sha256": digest(CYCLE8_PROTOCOL),
        "cycle8_selection_sha256": digest(cycle8 / "selection.json"),
    }
    if any(source[name] != value for name, value in actual.items()):
        raise ValueError("cycle9 frozen source lineage changed")
    selection7 = read_json(cycle7 / "selection.json")
    selection8 = read_json(cycle8 / "selection.json")
    resource7 = read_json(cycle7 / "resources-fit-density_85_catboost.json")
    baseline_manifest = read_json(cycle7 / "candidates/density_85_catboost/manifest.json")
    if (digest(cycle7 / "candidates/density_85_catboost/pipeline.joblib") !=
            baseline_manifest["pipeline_sha256"]):
        raise ValueError("cycle9 baseline train-scoring model differs from pinned manifest")
    if (selection7["selected"] is not None or selection8["selected"] is not None
            or resource7["status"] != "succeeded"
            or len(frozen7["feature_names"]) != 85
            or set(index7) != set(read_json(CYCLE7_PROTOCOL)["worlds"])
            or fit7["worlds_index_sha256"] != source["cycle7_worlds_index_sha256"]):
        raise ValueError("cycle9 requires negative prior selection and observed85 source")
    return cycle7, cycle8, frozen7


def register(cycle7, cycle8, output):
    output = Path(output).resolve()
    if output.exists():
        raise ValueError("cycle9 output must be fresh before preparation")
    protocol = read_json(PROTOCOL)
    _check_protocol(protocol)
    cycle7, cycle8, frozen7 = _parents(cycle7, cycle8, protocol)
    output.mkdir(parents=True)
    for name in (*SOURCE_FILES, "configs/phase4/lab-quality-cycle9.json"):
        target = output / "source-snapshot" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    record = {
        "protocol_sha256": digest(PROTOCOL),
        "source_sha256": source_hashes(),
        "cycle7_path": str(cycle7), "cycle8_path": str(cycle8),
        "cycle7_worlds_index_sha256": digest(cycle7 / "worlds-index.json"),
        "cycle8_selection_sha256": digest(cycle8 / "selection.json"),
        "cycle7_catboost_model_sha256": digest(
            cycle7 / "candidates/density_85_catboost/pipeline.joblib"),
        "feature_names": frozen7["feature_names"],
        "versions": _versions(),
        "status": "registered_before_cycle9_pair_preparation",
    }
    write_json(output / "preparation-registration.json", record)
    return record


def verify_registration(output):
    output = Path(output).resolve()
    protocol = read_json(PROTOCOL)
    _check_protocol(protocol)
    record = read_json(output / "preparation-registration.json")
    cycle7, cycle8, frozen7 = _parents(record["cycle7_path"], record["cycle8_path"], protocol)
    if (record["protocol_sha256"] != digest(PROTOCOL)
            or record["source_sha256"] != source_hashes()
            or record["cycle7_worlds_index_sha256"] != digest(cycle7 / "worlds-index.json")
            or record["cycle8_selection_sha256"] != digest(cycle8 / "selection.json")
            or record["cycle7_catboost_model_sha256"] != digest(
                cycle7 / "candidates/density_85_catboost/pipeline.joblib")
            or record["feature_names"] != frozen7["feature_names"]
            or record["versions"] != _versions()):
        raise ValueError("cycle9 preparation registration changed")
    for name in (*SOURCE_FILES, "configs/phase4/lab-quality-cycle9.json"):
        if digest(ROOT / name) != digest(output / "source-snapshot" / name):
            raise ValueError(f"cycle9 source snapshot changed: {name}")
    return cycle7, record, protocol


def training_parts(cycle7, protocol):
    parts = []
    worlds = []
    for kind in protocol["training_worlds"]:
        root = cycle7 / "worlds" / kind
        part = _part(root, read_json(root / "datasets.json"), "train")
        parts.append(part)
        worlds.extend([kind] * len(part[0]))
    matrix, labels, weights = stack_augmented_training(parts)
    datasets = np.concatenate([part[3] for part in parts])
    event_ids = np.concatenate([part[4] for part in parts])
    return matrix, labels, weights, np.asarray(worlds), datasets, event_ids


def materialize(output):
    output = Path(output).resolve()
    cycle7, record, protocol = verify_registration(output)
    target = output / "tail-pairs.npz"
    if target.exists() or (output / "pair-index.json").exists():
        raise ValueError("cycle9 pair preparation already attempted")
    matrix, labels, weights, worlds, datasets, event_ids = training_parts(cycle7, protocol)
    if matrix.shape != (539970, 85):
        raise ValueError("cycle9 expected exactly 539970 observed85 train rows")
    baseline_path = cycle7 / "candidates/density_85_catboost/pipeline.joblib"
    baseline = joblib.load(baseline_path)
    scores = np.asarray(baseline.predict_proba(matrix)[:, 1], dtype=np.float64)
    if scores.shape != (len(labels),) or not np.isfinite(scores).all():
        raise ValueError("cycle9 frozen baseline train scores invalid")
    pair = protocol["pair_mining"]
    built = build_tail_pairs(
        labels=labels, scores=scores, worlds=worlds.tolist(), datasets=datasets.tolist(),
        event_ids=event_ids.tolist(), parts=["train"] * len(labels), sample_weights=weights,
        hard_fraction=pair["hard_negative_fraction_per_world_dataset"],
        hard_per_positive=pair["hard_negatives_per_observed_positive"],
        uniform_per_positive=pair["uniform_nonhard_negatives_per_observed_positive"],
        seed=pair["seed"],
    )
    if (built["audit"]["rows"] != len(labels)
            or built["audit"]["pairs"] != int((labels == 1).sum()) * 10
            or built["audit"]["worlds"] != 5):
        raise ValueError("cycle9 pair audit differs from frozen ten-pair rule")
    np.savez_compressed(
        target, order=built["order"], group_ids=built["group_ids"],
        pairs=built["pairs"], pairs_weight=built["pairs_weight"],
        baseline_train_scores=scores, labels=labels, weights=weights,
        worlds=worlds, datasets=datasets, event_ids=event_ids,
    )
    index = {
        "tail_pairs_sha256": digest(target),
        "baseline_model_sha256": digest(baseline_path),
        "cycle7_worlds_index_sha256": record["cycle7_worlds_index_sha256"],
        "audit": built["audit"],
        "status": "train_only_pairs_frozen_before_cycle9_fit",
    }
    write_json(output / "pair-index.json", index)
    return index


def verify_materialization(output):
    output = Path(output).resolve()
    cycle7, record, protocol = verify_registration(output)
    index = read_json(output / "pair-index.json")
    if (index["tail_pairs_sha256"] != digest(output / "tail-pairs.npz")
            or index["baseline_model_sha256"] != record["cycle7_catboost_model_sha256"]
            or index["cycle7_worlds_index_sha256"] != record["cycle7_worlds_index_sha256"]
            or index["status"] != "train_only_pairs_frozen_before_cycle9_fit"):
        raise ValueError("cycle9 frozen pair materialization changed")
    with np.load(output / "tail-pairs.npz", allow_pickle=False) as saved:
        n = len(saved["labels"])
        order, pairs, group_ids, pair_weights = (
            saved["order"], saved["pairs"], saved["group_ids"], saved["pairs_weight"])
        if (n != 539970 or len(order) != n or len(group_ids) != n
                or pairs.shape != (index["audit"]["pairs"], 2)
                or pair_weights.shape != (len(pairs),)
                or not np.array_equal(np.sort(order), np.arange(n))
                or not np.isfinite(saved["baseline_train_scores"]).all()
                or (pairs < 0).any() or (pairs >= n).any()
                or not np.isfinite(pair_weights).all()
                or not np.allclose(pair_weights, 0.02)
                or not np.all(group_ids[:-1] <= group_ids[1:])
                or not np.all(group_ids[pairs[:, 0]] == group_ids[pairs[:, 1]])
                or not np.all(saved["labels"][order[pairs[:, 0]]] == 1)
                or not np.all(saved["labels"][order[pairs[:, 1]]] == 0)):
            raise ValueError("cycle9 saved train-only pair constraints differ")
    return cycle7, record, protocol, index


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--register", nargs=3, metavar=("CYCLE7", "CYCLE8", "OUTPUT"))
    parser.add_argument("--materialize", type=Path)
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args()
    if args.register:
        result = register(*(Path(value) for value in args.register))
    elif args.materialize:
        result = materialize(args.materialize)
    elif args.verify:
        result = verify_materialization(args.verify)[3]
    else:
        parser.error("one stage required")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
