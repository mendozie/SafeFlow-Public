"""Retrospective diagnosis of frozen development scores, never model selection.

Run from the repository root with the project Python and an unused output path:
  python -m scripts.phase4.reassess_cycle14 --output .local/reassessment.json
Requires the original local cycle13/14 artifacts; no training or final access.
"""

import argparse
import hashlib
import json
import platform
from pathlib import Path

import numpy as np

from safeflow.research_selection import choose_operating_point
from scripts.phase4.reassess_cycle14_misses import audit


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def ranking_ceilings(repo):
    run = repo / ".local/phase4/lab-quality/cycle14-20260929"
    protocol = read(run / "protocol.json")
    selection = read(run / "selection.json")
    result = {}
    for name in (
        "observation_mixture_xgb", "robust_weights_xgb", "sequence_xgb", "linear_logistic"
    ):
        directory = run / "candidates" / name
        manifest_path = directory / "manifest.json"
        manifest = read(manifest_path)
        assert digest(manifest_path) == selection["candidates"][name]["manifest_sha256"]
        assert manifest["protocol_sha256"] == digest(run / "protocol.json")
        controls = directory / "validation-controls.npz"
        assert digest(controls) == manifest["controls_sha256"]
        rows = []
        with np.load(controls, allow_pickle=False) as saved:
            for world in protocol["required_worlds"]:
                for group in np.unique(saved[world + "_groups"]):
                    mask = saved[world + "_groups"] == group
                    truth = saved[world + "_truth"][mask].astype(int)
                    scores = saved[world + "_scores"][mask]
                    best = choose_operating_point(truth.tolist(), scores.tolist())
                    metrics = best["metrics"]
                    # Independent integer cumulative-count check, including tied scores.
                    order = np.argsort(-scores, kind="stable")
                    ends = np.r_[np.flatnonzero(np.diff(scores[order]) != 0), len(scores) - 1]
                    tp = np.cumsum(truth[order])[ends]
                    fp = (ends + 1) - tp
                    valid = (fp * 200 <= int(sum(truth == 0))) & (tp >= fp)
                    optimum = int(tp[valid].max()) if valid.any() else 0
                    assert optimum == metrics["confusion_matrix"][1][1]
                    rows.append({
                        "world": world, "group": str(group),
                        "oracle_recall": metrics["recall"],
                        "oracle_pass": bool(best["feasible"] and metrics["recall"] >= 0.6),
                        "oracle_threshold_not_for_use": best["threshold"],
                        "confusion": metrics["confusion_matrix"],
                    })
        assert len(rows) == 32
        result[name] = {
            "controls_sha256": digest(controls), "manifest_sha256": digest(manifest_path),
            "oracle_passed": sum(row["oracle_pass"] for row in rows),
            "oracle_min_recall": min(row["oracle_recall"] for row in rows), "groups": rows,
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output must not already exist; preserve prior evidence")
    repo = Path(__file__).resolve().parents[2]
    result = {
        "scope": "Retrospective development diagnosis, not a new candidate or accepted threshold. "
                 "Per-group oracle uses truth; bounds only each saved scalar score ordering. "
                 "No fit, inference, final access or bank activation.",
        "date": "29-09-2026",
        "runtime": {"python": platform.python_version(), "numpy": np.__version__},
        "scripts": {
            path.relative_to(repo).as_posix(): digest(path)
            for path in (Path(__file__).resolve(), Path(__file__).with_name("reassess_cycle14_misses.py"))
        },
        "ranking_ceilings": ranking_ceilings(repo),
        "missed_group": audit(repo),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, sort_keys=True)
        stream.write("\n")
    print(json.dumps({"output": str(args.output), "sha256": digest(args.output),
                      "oracle_passed": {k: v["oracle_passed"] for k, v in result["ranking_ceilings"].items()},
                      "misses": result["missed_group"]["confusion"]}))


if __name__ == "__main__":
    main()
