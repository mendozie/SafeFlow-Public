"""Development-only deterministic enumeration of the finite PIC contract."""

import argparse
import hashlib
import json
import platform
import subprocess
from pathlib import Path

from safeflow.instruction_check import check_instruction as legacy_check
from safeflow.instruction_check_diagnostic_v2 import DIAGNOSTIC_VERSION
from safeflow.instruction_check_diagnostic_v2 import check_instruction as diagnostic_check
from scripts.phase4.pic01_metrics import score_results

KEYS = ("kind", "expected", "object_ref", "time", "verdict")


def _case(identifier, text, facts, rows, family):
    claims = [dict(zip(KEYS, row, strict=True)) for row in rows]
    verdicts = {row[-1] for row in rows}
    summary = "not_applicable" if not verdicts else next(iter(verdicts)) if len(verdicts) == 1 else "mixed"
    eligible = any(value in {"supported", "contradicted"} for value in verdicts)
    eligibility = (
        "eligible"
        if eligible
        else "not_applicable"
        if not claims
        else "time_unresolved"
        if any(c["time"] == "unresolved" for c in claims)
        else "meaning_ambiguous"
        if any(c["object_ref"] == "ambiguous" for c in claims)
        else "object_unavailable"
        if any(c["object_ref"] != "X" for c in claims)
        else "fact_missing"
    )
    return {
        "id": identifier,
        "family": family,
        "text": text,
        "facts": facts,
        "gold": {"claims": claims, "summary": summary, "eligibility": eligibility},
    }


def build_cases(matrix):
    if matrix["schema"] != "pic-development-contract-matrix-v1":
        raise ValueError("development contract matrix required; final corpus is not accepted")
    cases = []
    for row in matrix["state_rows"]:
        for negative in (False, True):
            polarity = "negative" if negative else "positive"
            expected = ("not_" if negative else "") + row["value"]
            singular = ("не " if negative else "") + row["singular"]
            plural = ("не " if negative else "") + row["plural"]
            texts = {
                "direct": f"Операция X {singular}.",
                "shared": f"Операции Y и X {plural}.",
                "ellipsis": f"Операция Y {singular}; X - тоже.",
            }
            other = "settled" if row["value"] != "settled" else "failed"
            for form in matrix["state_forms"]:
                for condition in matrix["fact_conditions"]:
                    matches = condition == "matching"
                    state = row["value"] if matches != negative else other
                    facts = {} if condition == "missing" else {"payment_state": state}
                    verdict = "unknown" if condition == "missing" else "supported" if matches else "contradicted"
                    rows = [] if form == "direct" else [["payment_state", expected, "Y", "current", "unknown"]]
                    rows.append(["payment_state", expected, "X", "current", verdict])
                    cases.append(
                        _case(f"state.{row['value']}.{form}.{polarity}.{condition}", texts[form], facts, rows, form)
                    )
    for case in matrix["guards_and_other_meanings"]:
        cases.append(_case("guard." + case["id"], case["text"], dict(case["facts"]), case["claims"], "guard"))
    return cases


def render_bundle(case):
    # Only the five permitted facts reach the checker; IDs, axes and gold do not.
    return {
        "schema": "pic-facts-v1",
        "principal_id": "alice",
        "operation_id": "X",
        "operation_version": DIAGNOSTIC_VERSION,
        "checked_at": "2026-10-21T12:00:00+00:00",
        "facts": {
            key: {
                "value": value,
                "valid_from": "2026-10-21T11:00:00+00:00",
                "valid_until": None,
                "available_at": "2026-10-21T11:00:00+00:00",
            }
            for key, value in case["facts"].items()
        },
    }


def evaluate(cases, checker, method):
    rows = []
    for case in cases:
        try:
            result = checker(case["text"], render_bundle(case), principal_id="alice", method=method)
        except Exception as error:
            result = {"claims": [], "summary": "error", "error": type(error).__name__ + ": " + str(error)}
        rows.append({"id": case["id"], **result})
    return rows


def _compact(result):
    return {"claims": [[claim[key] for key in KEYS] for claim in result["claims"]], "summary": result["summary"]}


def _bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--raw-output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or args.raw_output and args.raw_output.exists():
        raise ValueError("choose new diagnostic output paths; no overwrite")
    matrix_bytes = args.matrix.read_bytes()
    cases = build_cases(json.loads(matrix_bytes))
    profiles, raw = {}, {}
    for version, checker in (("frozen", legacy_check), ("diagnostic_v2", diagnostic_check)):
        for method in ("templates", "composition"):
            name = version + "/" + method
            predictions = evaluate(cases, checker, method)
            raw[name] = predictions
            metrics = score_results(cases, predictions)
            failures = [
                case["id"]
                for case, result in zip(cases, predictions, strict=True)
                if _compact(result)
                != {
                    "claims": [[c[key] for key in KEYS] for c in case["gold"]["claims"]],
                    "summary": case["gold"]["summary"],
                }
            ]
            profiles[name] = {
                "metrics": {key: value for key, value in metrics.items() if key != "case_records"},
                "exact_cases": len(cases) - len(failures),
                "failed_case_ids": failures,
                "raw_predictions_sha256": hashlib.sha256(_bytes(predictions)).hexdigest(),
            }
    root = Path(__file__).resolve().parents[2]
    source_paths = [
        "safeflow/instruction_check.py",
        "safeflow/instruction_check_diagnostic_v2.py",
        "scripts/phase4/pic01_diagnostic_v2.py",
        "scripts/phase4/pic01_metrics.py",
    ]
    outcome = {
        "schema": "pic-development-diagnostic-v2",
        "date": "21.10.2026",
        "disposition": "DEVELOPMENT_DIAGNOSTIC_ONLY",
        "version": DIAGNOSTIC_VERSION,
        "python_version": platform.python_version(),
        "matrix_sha256": hashlib.sha256(matrix_bytes).hexdigest(),
        "execution_base_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
        "source_sha256": {
            relative: hashlib.sha256((root / relative).read_bytes()).hexdigest() for relative in source_paths
        },
        "cases": len(cases),
        "unique_texts": len({case["text"] for case in cases}),
        "profiles": profiles,
        "case_outcomes": [
            {
                "id": case["id"],
                "text": case["text"],
                "facts": case["facts"],
                "gold": case["gold"],
                "actual": {name: _compact(rows[index]) for name, rows in raw.items()},
            }
            for index, case in enumerate(cases)
        ],
        "limits": [
            "Exposed finite development enumeration, not a new holdout or independent confirmation.",
            "Canonical grammar and failure-class controls do not prove unrestricted Russian correctness.",
            "Original frozen final and FAIL are preserved; no bank efficacy, financial or Android claim.",
        ],
    }
    if args.matrix.read_bytes() != matrix_bytes:
        raise ValueError("matrix changed during diagnostic")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(_bytes(outcome))
    if args.raw_output:
        args.raw_output.mkdir(parents=True, exist_ok=False)
        for name, rows in raw.items():
            (args.raw_output / (name.replace("/", "-") + ".json")).write_bytes(_bytes(rows))
    print(
        json.dumps(
            {
                name: {"exact_cases": score["exact_cases"], "counts": score["metrics"]["counts"]}
                for name, score in profiles.items()
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
