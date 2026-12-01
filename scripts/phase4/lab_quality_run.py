"""Bounded fixed-data quality experiment on frozen H3 public observations."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import joblib
import numpy as np
from sklearn.pipeline import Pipeline
from xgboost import XGBClassifier

from safeflow.auth_features import AUTH_FEATURE_NAMES
from safeflow.experiment import digest, runtime_context, write_json
from safeflow.research_selection import choose_grouped_operating_point
from scripts.phase2.access_development import ObservedTrainingColumns
from scripts.phase4.lab_quality_features import FEATURE_NAMES, feature_rows

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle1.json"
SOURCES = (
    "scripts/phase4/lab_quality_features.py",
    "scripts/phase4/lab_quality_run.py",
    "scripts/phase2/access_development.py",
    "safeflow/research_selection.py",
    "safeflow/auth_features.py",
)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path):
    with Path(path).open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCES}


def prepare(source, output):
    if output.exists():
        raise ValueError("fresh output required")
    source = source.resolve()
    evidence = read_json(ROOT / "docs/phase2/auth-development-evidence.json")
    if digest(source / "datasets.json") != evidence["artifact_sha256"]["datasets.json"]:
        raise ValueError("H3 dataset index differs from published evidence")
    protocol = read_json(PROTOCOL)
    if len(protocol["candidates"]) != protocol["resources"]["maximum_completed_new_fits"]:
        raise ValueError("candidate budget mismatch")
    records = [r for r in read_json(source / "datasets.json") if r["condition"] == "capability"]
    if len(records) != 6 or {(r["prevalence"], r["seed"]) for r in records} != {
        (prevalence, seed) for prevalence in ("0.01", "0.05") for seed in (83001, 83002, 83003)
    }:
        raise ValueError("six frozen H3 capability development groups required")
    output.mkdir(parents=True)
    write_json(output / "preregistration.json", {
        "protocol_sha256": digest(PROTOCOL), "source_sha256": source_hashes(),
        "h3_datasets_sha256": digest(source / "datasets.json"),
        "h3_source": str(source), "environment": runtime_context(),
        "feature_names": [*AUTH_FEATURE_NAMES, *FEATURE_NAMES],
        "status": "registered_before_any_new_fit",
    })
    (output / "matrices").mkdir()
    derived = []
    for record in records:
        directory = source / record["path"]
        for name in ("matrix.npz", "schema.json", "events.jsonl", "auth-logs.jsonl", "payment-access-links.jsonl"):
            if digest(directory / name) != record["file_hashes"][name]:
                raise ValueError(f"H3 input hash mismatch: {record['dataset_id']}:{name}")
        schema = read_json(directory / "schema.json")
        if schema["feature_names"] != list(AUTH_FEATURE_NAMES):
            raise ValueError("H3 feature schema mismatch")
        events = read_jsonl(directory / "events.jsonl")
        extension = feature_rows(
            events, read_jsonl(directory / "auth-logs.jsonl"), read_jsonl(directory / "payment-access-links.jsonl")
        )
        with np.load(directory / "matrix.npz", allow_pickle=False) as saved:
            ids = saved["event_ids"]
            if len(events) != len(ids) or [r["event_id"] for r in events] != ids.tolist():
                raise ValueError("extended rows are not aligned to H3 matrix")
            x = np.concatenate((saved["X"], extension), axis=1)
            if x.shape[1] != 61 + len(FEATURE_NAMES) or not np.isfinite(x[~np.isnan(x)]).all():
                raise ValueError("invalid extended numeric matrix")
            target = output / "matrices" / (record["dataset_id"] + ".npz")
            np.savez_compressed(target, X=x, observed_labels=saved["observed_labels"],
                                is_fraud=saved["is_fraud"], event_ids=ids, case_ids=saved["case_ids"], part=saved["part"])
        derived.append({"dataset_id": record["dataset_id"], "prevalence": record["prevalence"],
                        "seed": record["seed"], "source_hashes": record["file_hashes"],
                        "matrix": target.relative_to(output).as_posix(), "sha256": digest(target)})
        print(f"prepared {record['dataset_id']}", flush=True)
    write_json(output / "derived-datasets.json", derived)
    return derived


def verify_frozen(output):
    frozen = read_json(output / "preregistration.json")
    if digest(PROTOCOL) != frozen["protocol_sha256"] or source_hashes() != frozen["source_sha256"]:
        raise ValueError("protocol or research source changed after registration")
    source = Path(frozen["h3_source"])
    if digest(source / "datasets.json") != frozen["h3_datasets_sha256"]:
        raise ValueError("H3 source index changed")
    derived = read_json(output / "derived-datasets.json")
    for row in derived:
        if digest(output / row["matrix"]) != row["sha256"]:
            raise ValueError("derived matrix changed")
    return frozen, derived


def part_matrix(output, records, part):
    x_parts, y_parts, groups, ids = [], [], [], []
    for row in records:
        with np.load(output / row["matrix"], allow_pickle=False) as data:
            mask = data["part"] == part
            x_parts.append(data["X"][mask])
            y_parts.append(data["observed_labels"][mask])
            ids.extend(data["event_ids"][mask].tolist())
            groups.extend([f"{row['prevalence']}:{row['seed']}"] * int(mask.sum()))
    if not x_parts or any(len(x) == 0 for x in x_parts):
        raise ValueError("empty development part")
    return np.concatenate(x_parts), np.concatenate(y_parts), groups, ids


def fit_one(output, candidate_id):
    frozen, records = verify_frozen(output)
    protocol = read_json(PROTOCOL)
    candidate = next((r for r in protocol["candidates"] if r["id"] == candidate_id), None)
    if candidate is None:
        raise ValueError("candidate absent from fixed schedule")
    directory = output / "candidates" / candidate_id
    if directory.exists():
        raise ValueError("candidate attempt already exists")
    directory.mkdir(parents=True)
    write_json(directory / "state.json", {"status": "started", "candidate_id": candidate_id})
    train_x, train_y, _, _ = part_matrix(output, records, "train")
    validation_x, validation_y, groups, ids = part_matrix(output, records, "validation")
    if set(train_y.tolist()) != {0, 1} or set(validation_y.tolist()) != {0, 1}:
        raise ValueError("both observed classes required")
    model = Pipeline([
        ("observed_columns", ObservedTrainingColumns()),
        ("classifier", XGBClassifier(**candidate["parameters"], missing=np.nan)),
    ])
    model.fit(train_x, train_y)
    scores = np.asarray(model.predict_proba(validation_x)[:, 1], dtype=np.float64)
    if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
        raise ValueError("invalid validation scores")
    choice = choose_grouped_operating_point(validation_y.tolist(), scores.tolist(), groups,
                                             max_fpr=protocol["selection"]["max_fpr"],
                                             min_precision=protocol["selection"]["min_precision"])
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(directory / "validation-controls.npz", X=validation_x, scores=scores,
                        labels=validation_y, groups=np.asarray(groups), event_ids=np.asarray(ids))
    manifest = {"candidate_id": candidate_id, "parameters": candidate["parameters"],
                "feature_names": frozen["feature_names"], "source_sha256": frozen["source_sha256"],
                "protocol_sha256": frozen["protocol_sha256"],
                "input_sha256": {r["dataset_id"]: r["sha256"] for r in records},
                "pipeline_sha256": digest(directory / "pipeline.joblib"),
                "controls_sha256": digest(directory / "validation-controls.npz"),
                "validation": choice, "environment": runtime_context()}
    write_json(directory / "manifest.json", manifest)
    result = subprocess.run([sys.executable, "-m", "scripts.phase4.lab_quality_run", "--verify",
                             str(directory), digest(directory / "manifest.json")],
                            cwd=ROOT, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"reload verification failed: {result.stderr}")
    write_json(directory / "reload.json", json.loads(result.stdout))
    write_json(directory / "state.json", {"status": "complete", "candidate_id": candidate_id})
    return {"candidate_id": candidate_id, "validation": choice, "manifest_sha256": digest(directory / "manifest.json")}


def verify_candidate(directory, expected_hash):
    if digest(directory / "manifest.json") != expected_hash:
        raise ValueError("candidate manifest hash mismatch")
    manifest = read_json(directory / "manifest.json")
    if digest(PROTOCOL) != manifest["protocol_sha256"] or source_hashes() != manifest["source_sha256"]:
        raise ValueError("source/protocol hash mismatch")
    if digest(directory / "pipeline.joblib") != manifest["pipeline_sha256"]:
        raise ValueError("pipeline hash mismatch")
    if digest(directory / "validation-controls.npz") != manifest["controls_sha256"]:
        raise ValueError("controls hash mismatch")
    if runtime_context()["versions"] != manifest["environment"]["versions"]:
        raise ValueError("runtime package versions mismatch")
    model = joblib.load(directory / "pipeline.joblib")
    if not isinstance(model, Pipeline) or list(model.named_steps) != ["observed_columns", "classifier"]:
        raise ValueError("unexpected Pipeline contract")
    with np.load(directory / "validation-controls.npz", allow_pickle=False) as data:
        restored = model.predict_proba(data["X"])[:, 1]
        error = float(np.max(np.abs(restored - data["scores"])))
        rows = len(restored)
    if error != 0:
        raise ValueError("reload scores differ")
    return {"verified": True, "rows": rows, "max_abs_error": error}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prepare", nargs=2, metavar=("H3_ARCHIVE", "OUTPUT"))
    parser.add_argument("--fit", nargs=2, metavar=("OUTPUT", "CANDIDATE"))
    parser.add_argument("--verify", nargs=2, metavar=("CANDIDATE_DIR", "MANIFEST_SHA256"))
    args = parser.parse_args()
    if args.prepare:
        print(json.dumps(prepare(Path(args.prepare[0]), Path(args.prepare[1])), ensure_ascii=False))
    elif args.fit:
        print(json.dumps(fit_one(Path(args.fit[0]), args.fit[1]), ensure_ascii=False))
    elif args.verify:
        print(json.dumps(verify_candidate(Path(args.verify[0]), args.verify[1]), ensure_ascii=False))
    else:
        parser.error("one stage is required")


if __name__ == "__main__":
    main()
