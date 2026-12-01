"""Post-fit development-only ranking audit; never selects a final threshold."""

import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

from safeflow.experiment import digest, write_json
from safeflow.research_selection import choose_operating_point
from scripts.phase4.lab_quality_cycle3 import read_json, read_jsonl


def diagnose(output):
    output = Path(output)
    frozen = read_json(output / "preregistration.json")
    source = Path(frozen["h3_source"])
    cases = {}
    for record in read_json(output / "paired-datasets.json"):
        truth = read_jsonl(source / "datasets" / record["dataset_id"] / "truth.jsonl")
        group = f"{record['prevalence']}:{record['seed']}"
        cases.update({(group, row["event_id"]): row["scenario"] for row in truth})
    results = []
    for candidate in ("old_world_61", "old_world_financial_70", "new_world_61", "new_world_financial_70"):
        directory = output / "candidates" / candidate
        manifest = read_json(directory / "manifest.json")
        if digest(directory / "pipeline.joblib") != manifest["pipeline_sha256"]:
            raise ValueError("candidate model changed")
        with np.load(directory / "validation-controls.npz", allow_pickle=False) as control:
            for world in ("old", "new"):
                labels, scores = control[f"{world}_labels"], control[f"{world}_scores"]
                groups, ids = control[f"{world}_groups"], control[f"{world}_event_ids"]
                for group in sorted(set(groups.tolist())):
                    mask = groups == group
                    y, s = labels[mask], scores[mask]
                    event_ids = ids[mask]
                    rank = np.argsort(-s, kind="stable")[:50]
                    top_scenarios = Counter(cases[(group, event_ids[i])] for i in rank)
                    choice = choose_operating_point(y.tolist(), s.tolist(), max_fpr=0.005, min_precision=0.5)
                    results.append({"candidate": candidate, "tested_world": world, "group": group,
                                    "n": int(len(y)), "fraud_n": int(y.sum()),
                                    "average_precision": float(average_precision_score(y, s)),
                                    "roc_auc": float(roc_auc_score(y, s)),
                                    "own_group_feasible": choice["feasible"],
                                    "own_group_recall": choice["metrics"]["recall"],
                                    "top50_scenarios": dict(top_scenarios)})
    target = output / "postfit-development-ranking.json"
    write_json(target, {"status": "posthoc_development_diagnostic_only", "rows": results,
                        "source_sha256": digest(Path(__file__))})
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    print(json.dumps({"path": str(diagnose(args.output))}, ensure_ascii=False))


if __name__ == "__main__":
    main()
