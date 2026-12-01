"""Paired 2x2 research comparison for new hypothetical prepayment observations."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import joblib
import numpy as np
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from xgboost import XGBClassifier

from safeflow.auth_features import AUTH_FEATURE_NAMES
from safeflow.experiment import digest, runtime_context, write_json
from safeflow.research_selection import choose_grouped_operating_point
from scripts.phase2.access_development import ObservedTrainingColumns
from scripts.phase4.lab_quality_signals import SIGNAL_NAMES, signal_rows

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle2.json"
SOURCES = (
    "scripts/phase4/lab_quality_cycle2.py",
    "scripts/phase4/lab_quality_signals.py",
    "scripts/phase2/access_development.py",
    "safeflow/research_selection.py",
    "safeflow/auth_features.py",
)
INDICES = {
    "baseline": list(range(61)),
    "cop": list(range(65)),
    "reports": [*range(61), 65, 66],
    "cop_reports": list(range(67)),
}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path):
    with Path(path).open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def source_hashes():
    return {name: digest(ROOT / name) for name in SOURCES}


def overlay_kwargs(protocol, variant=None):
    values = dict(protocol["new_observations"])
    values.update(variant or {})
    return {
        "seed": values["overlay_seed"],
        "cop_coverage": values["cop_coverage"],
        "report_coverage": values["report_coverage"],
        "fraud_report_probability": values["fraud_report_probability"],
        "lawful_report_probability": values["lawful_report_probability"],
        "minimum_report_delay_hours": values["minimum_report_delay_hours"],
        "maximum_report_delay_hours": values["maximum_report_delay_hours"],
        "entry_behavior": values["name_entry_assumptions"],
    }


def materialize(source, output, record, kwargs):
    directory = source / record["path"]
    for name in ("matrix.npz", "schema.json", "events.jsonl", "truth.jsonl", "recipient-traces.jsonl"):
        if digest(directory / name) != record["file_hashes"][name]:
            raise ValueError(f"source dataset hash mismatch: {record['dataset_id']}:{name}")
    if read_json(directory / "schema.json")["feature_names"] != list(AUTH_FEATURE_NAMES):
        raise ValueError("source feature schema mismatch")
    events = read_jsonl(directory / "events.jsonl")
    signals, audit = signal_rows(events, read_jsonl(directory / "truth.jsonl"),
                                 read_jsonl(directory / "recipient-traces.jsonl"), **kwargs)
    with np.load(directory / "matrix.npz", allow_pickle=False) as saved:
        if [e["event_id"] for e in events] != saved["event_ids"].tolist():
            raise ValueError("signals and frozen matrix row order differ")
        x = np.concatenate((saved["X"], signals), axis=1)
        target = output / "matrices" / (record["dataset_id"] + ".npz")
        np.savez_compressed(target, X=x, observed_labels=saved["observed_labels"],
                            is_fraud=saved["is_fraud"], event_ids=saved["event_ids"],
                            case_ids=saved["case_ids"], part=saved["part"])
    audit_path = output / "signal-audits" / (record["dataset_id"] + ".json")
    write_json(audit_path, audit)
    return {"dataset_id": record["dataset_id"], "prevalence": record["prevalence"],
            "seed": record["seed"], "source_file_hashes": record["file_hashes"],
            "matrix": target.relative_to(output).as_posix(), "matrix_sha256": digest(target),
            "signal_audit": audit_path.relative_to(output).as_posix(), "signal_audit_sha256": digest(audit_path)}


def prepare(source, output):
    if output.exists():
        raise ValueError("fresh output required")
    source = source.resolve()
    evidence = read_json(ROOT / "docs/phase2/auth-development-evidence.json")
    if digest(source / "datasets.json") != evidence["artifact_sha256"]["datasets.json"]:
        raise ValueError("H3 dataset index differs from published evidence")
    protocol = read_json(PROTOCOL)
    if protocol["fit_schedule"] != list(INDICES) or len(INDICES) != protocol["resources"]["maximum_completed_new_fits"]:
        raise ValueError("fixed 2x2 schedule differs")
    records = [r for r in read_json(source / "datasets.json") if r["condition"] == "capability"]
    if len(records) != 6 or {(r["prevalence"], r["seed"]) for r in records} != {
        (p, s) for p in ("0.01", "0.05") for s in (83001, 83002, 83003)
    }:
        raise ValueError("exact six H3 capability groups required")
    output.mkdir(parents=True)
    (output / "matrices").mkdir()
    (output / "signal-audits").mkdir()
    write_json(output / "preregistration.json", {
        "protocol_sha256": digest(PROTOCOL), "source_sha256": source_hashes(),
        "h3_datasets_sha256": digest(source / "datasets.json"), "h3_source": str(source),
        "environment": runtime_context(), "feature_names": [*AUTH_FEATURE_NAMES, *SIGNAL_NAMES],
        "status": "registered_before_fit",
    })
    derived = []
    for record in records:
        derived.append(materialize(source, output, record, overlay_kwargs(protocol)))
        print(f"prepared {record['dataset_id']}", flush=True)
    write_json(output / "derived-datasets.json", derived)
    return derived


def verify_frozen(output):
    frozen = read_json(output / "preregistration.json")
    if digest(PROTOCOL) != frozen["protocol_sha256"] or source_hashes() != frozen["source_sha256"]:
        raise ValueError("protocol/source changed after registration")
    source = Path(frozen["h3_source"])
    if digest(source / "datasets.json") != frozen["h3_datasets_sha256"]:
        raise ValueError("frozen dataset index changed")
    records = read_json(output / "derived-datasets.json")
    for row in records:
        if digest(output / row["matrix"]) != row["matrix_sha256"]:
            raise ValueError("derived matrix changed")
        if digest(output / row["signal_audit"]) != row["signal_audit_sha256"]:
            raise ValueError("signal audit changed")
    return frozen, records


def part_matrix(output, records, part):
    xx, yy, groups, ids = [], [], [], []
    for row in records:
        with np.load(output / row["matrix"], allow_pickle=False) as data:
            mask = data["part"] == part
            xx.append(data["X"][mask])
            yy.append(data["observed_labels"][mask])
            ids.extend(data["event_ids"][mask].tolist())
            groups.extend([f"{row['prevalence']}:{row['seed']}"] * int(mask.sum()))
    if not xx or any(len(x) == 0 for x in xx):
        raise ValueError("empty development part")
    return np.concatenate(xx), np.concatenate(yy), groups, ids


def build_pipeline(candidate, protocol):
    if candidate not in INDICES or candidate not in protocol["fit_schedule"]:
        raise ValueError("candidate absent from 2x2 schedule")
    if len(AUTH_FEATURE_NAMES) != 61 or len(SIGNAL_NAMES) != 6:
        raise ValueError("feature width changed")
    return Pipeline([
        ("signals", ColumnTransformer([("selected", "passthrough", INDICES[candidate])], remainder="drop")),
        ("observed_columns", ObservedTrainingColumns()),
        ("classifier", XGBClassifier(**protocol["model"]["parameters"], missing=np.nan)),
    ])


def fit_one(output, candidate):
    frozen, records = verify_frozen(output)
    protocol = read_json(PROTOCOL)
    directory = output / "candidates" / candidate
    if directory.exists():
        raise ValueError("candidate attempt already exists")
    directory.mkdir(parents=True)
    write_json(directory / "state.json", {"status": "started", "candidate_id": candidate})
    train_x, train_y, _, _ = part_matrix(output, records, "train")
    val_x, val_y, groups, ids = part_matrix(output, records, "validation")
    if set(train_y.tolist()) != {0, 1} or set(val_y.tolist()) != {0, 1}:
        raise ValueError("both observed classes required")
    model = build_pipeline(candidate, protocol)
    model.fit(train_x, train_y)
    scores = np.asarray(model.predict_proba(val_x)[:, 1], dtype=np.float64)
    if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
        raise ValueError("invalid validation scores")
    choice = choose_grouped_operating_point(val_y.tolist(), scores.tolist(), groups,
                                             max_fpr=protocol["selection"]["max_fpr"],
                                             min_precision=protocol["selection"]["min_precision"])
    joblib.dump(model, directory / "pipeline.joblib")
    np.savez_compressed(directory / "validation-controls.npz", X=val_x, scores=scores,
                        labels=val_y, groups=np.asarray(groups), event_ids=np.asarray(ids))
    write_json(directory / "manifest.json", {
        "candidate_id": candidate, "selected_indices": INDICES[candidate],
        "feature_names": frozen["feature_names"], "parameters": protocol["model"]["parameters"],
        "source_sha256": frozen["source_sha256"], "protocol_sha256": frozen["protocol_sha256"],
        "input_sha256": {r["dataset_id"]: r["matrix_sha256"] for r in records},
        "pipeline_sha256": digest(directory / "pipeline.joblib"),
        "controls_sha256": digest(directory / "validation-controls.npz"),
        "validation": choice, "versions": runtime_context()["versions"],
    })
    check = subprocess.run([sys.executable, "-m", "scripts.phase4.lab_quality_cycle2", "--verify",
                            str(directory), digest(directory / "manifest.json")],
                           cwd=ROOT, capture_output=True, text=True)
    if check.returncode:
        raise RuntimeError(f"reload verification failed: {check.stderr}")
    write_json(directory / "reload.json", json.loads(check.stdout))
    write_json(directory / "state.json", {"status": "complete", "candidate_id": candidate})
    return {"candidate_id": candidate, "validation": choice,
            "manifest_sha256": digest(directory / "manifest.json")}


def verify_candidate(directory, expected_hash):
    if digest(directory / "manifest.json") != expected_hash:
        raise ValueError("manifest hash mismatch")
    manifest = read_json(directory / "manifest.json")
    if digest(PROTOCOL) != manifest["protocol_sha256"] or source_hashes() != manifest["source_sha256"]:
        raise ValueError("research source/protocol changed")
    if digest(directory / "pipeline.joblib") != manifest["pipeline_sha256"]:
        raise ValueError("Pipeline hash mismatch")
    if digest(directory / "validation-controls.npz") != manifest["controls_sha256"]:
        raise ValueError("control matrix hash mismatch")
    if runtime_context()["versions"] != manifest["versions"]:
        raise ValueError("package versions differ")
    model = joblib.load(directory / "pipeline.joblib")
    if not isinstance(model, Pipeline) or list(model.named_steps) != ["signals", "observed_columns", "classifier"]:
        raise ValueError("saved Pipeline contract mismatch")
    if model.named_steps["signals"].transformers_[0][2] != manifest["selected_indices"]:
        raise ValueError("saved column selection differs")
    with np.load(directory / "validation-controls.npz", allow_pickle=False) as data:
        restored = model.predict_proba(data["X"])[:, 1]
        rows, error = len(restored), float(np.max(np.abs(restored - data["scores"])))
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
        parser.error("one stage required")


if __name__ == "__main__":
    main()
