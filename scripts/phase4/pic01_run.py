"""Reproducible bounded PIC evaluation; inputs and labels remain separate."""

import argparse
import hashlib
import json
import platform
import subprocess
import time
from pathlib import Path

from safeflow.instruction_check import check_instruction
from scripts.phase4.pic01_metrics import score_results


def render_bundle(case):
    """Project only the registered server-visible facts, never IDs/family/gold."""
    at = "2026-10-20T12:00:00+00:00"
    available = "2026-10-20T11:00:00+00:00"
    return {
        "schema": "pic-facts-v1",
        "principal_id": "alice",
        "operation_id": "X",
        "operation_version": "constructed-v1",
        "checked_at": at,
        "facts": {
            key: {"value": value, "valid_from": available, "valid_until": None, "available_at": available}
            for key, value in case["facts"].items()
        },
    }


def evaluate(corpus, method):
    predictions = []
    start = time.perf_counter()
    for case in corpus["cases"]:
        snapshot = render_bundle(case)
        try:
            result = check_instruction(case["text"], snapshot, principal_id="alice", method=method)
        except Exception as error:
            # Retain method failures as cases; process interrupts still stop.
            result = {"claims": [], "summary": "error", "error": type(error).__name__ + ": " + str(error)}
        predictions.append({"id": case["id"], **result})
    elapsed = time.perf_counter() - start
    score = score_results(corpus["cases"], predictions)
    return {"method": method, "elapsed_seconds": elapsed, "metrics": score}, predictions


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--split", choices=["development", "selection"], default="development")
    parser.add_argument(
        "--methods", nargs="+", choices=["templates", "composition"], default=["templates", "composition"]
    )
    args = parser.parse_args()
    corpus = json.loads(args.corpus.read_text(encoding="utf-8"))
    if corpus["schema"] != "pic-corpus-v1" or corpus["split"] != args.split:
        raise ValueError(
            "this version admits development only by default; use --split selection for selection; final requires frozen admission"
        )
    args.output.mkdir(parents=True, exist_ok=False)
    scores = []
    for method in args.methods:
        score, predictions = evaluate(corpus, method)
        scores.append(score)
        (args.output / (method + "-predictions.json")).write_text(
            json.dumps(predictions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
    root = Path(__file__).resolve().parents[2]
    sources = ["scripts/phase4/pic01_run.py", "scripts/phase4/pic01_metrics.py", "safeflow/instruction_check.py"]
    git_head = None
    working_tree_clean = None
    if (root / ".git").exists():
        try:
            git_head = subprocess.check_output(
                ["git", "rev-parse", "--verify", "HEAD"], cwd=root, text=True, stderr=subprocess.DEVNULL
            ).strip()
            working_tree_clean = not subprocess.check_output(
                ["git", "status", "--porcelain"], cwd=root, text=True, stderr=subprocess.DEVNULL
            ).strip()
        except FileNotFoundError, subprocess.CalledProcessError:
            pass  # Source hashes below also identify standalone archives.
    manifest = {
        "schema": "pic-run-v1",
        "split": corpus["split"],
        "python_version": platform.python_version(),
        "corpus_sha256": hashlib.sha256(args.corpus.read_bytes()).hexdigest(),
        "code_sha256": {rel: hashlib.sha256((root / rel).read_bytes()).hexdigest() for rel in sources},
        "git_head": git_head,
        "working_tree_clean": working_tree_clean,
        "results": scores,
        "verdict": corpus["split"].upper() + "_DIAGNOSTIC_ONLY",
    }
    (args.output / "result.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(
        json.dumps(
            [
                {"method": r["method"], **{k: v for k, v in r["metrics"].items() if k not in {"case_records"}}}
                for r in scores
            ],
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
