"""Frozen PIC unseen-check measurement; extraction is never fitted here."""

import argparse
import ast
import copy
import hashlib
import json
import platform
import re
import subprocess
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from fractions import Fraction
from pathlib import Path

PROFILES = ("frozen/templates", "frozen/composition", "diagnostic_v2/templates", "diagnostic_v2/composition")
STATES = {
    "screening",
    "awaiting_review",
    "awaiting_confirmation",
    "cooling_off",
    "settled",
    "cancelled",
    "declined",
    "expired",
    "failed",
}
FACTS = {"target_owned", "payment_state", "prepared_action", "action_target", "cancel_available"}
VERDICTS = {"supported", "contradicted", "unknown"}


def verify_pins(root, pins):
    actual = {}
    for relative, expected in pins.items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root.resolve()) or Path(relative).is_absolute():
            raise ValueError("repository-relative frozen pin required")
        actual[relative] = _sha(path)
        if actual[relative] != expected:
            raise ValueError("frozen pin mismatch: " + relative)
    return actual


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def load_pinned(path, expected):
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("input hash mismatch: " + Path(path).name)
    return json.loads(data)


def validate_claim(c):
    kind, expected = c["kind"], c["expected"]
    valid = (
        (kind == "own_account" and type(expected) is bool)
        or (kind == "payment_state" and isinstance(expected, str) and expected in STATES | {"not_" + s for s in STATES})
        or (kind == "cancel_action" and expected in {"cancel", "not_cancel"})
    )
    if (
        not valid
        or c["verdict"] not in VERDICTS
        or c["time"] not in {"current", "unresolved"}
        or not isinstance(c["object_ref"], str)
        or not c["object_ref"]
    ):
        raise ValueError("invalid semantic claim")


def gold_eligibility(claims):
    if any(c["verdict"] in {"supported", "contradicted"} for c in claims):
        return "eligible"
    if not claims:
        return "not_applicable"
    if any(c["time"] == "unresolved" for c in claims):
        return "time_unresolved"
    if any(c["object_ref"] == "ambiguous" for c in claims):
        return "meaning_ambiguous"
    if any(c["object_ref"] != "X" for c in claims):
        return "object_unavailable"
    return "fact_missing"


def validate_corpus(corpus, design):
    cases = corpus["cases"]
    ids = [c["id"] for c in cases]
    if len(cases) != design["cases"] or len(set(ids)) != len(ids):
        raise ValueError("case count or unique IDs")
    groups = {}
    for c in cases:
        if (
            not isinstance(c["text"], str)
            or not c["text"]
            or len(c["text"]) > 20000
            or not isinstance(c["family"], str)
        ):
            raise ValueError("text and family required")
        if set(c["facts"]) - FACTS:
            raise ValueError("unavailable fact field")
        for key, value in c["facts"].items():
            if key in {"target_owned", "cancel_available"}:
                valid = type(value) is bool
            elif key == "payment_state":
                valid = isinstance(value, str) and value in STATES
            elif key == "prepared_action":
                valid = isinstance(value, str) and value in {"cancel", "new_debit", "refund", "unavailable"}
            else:
                valid = isinstance(value, str) and bool(value)
            if not valid:
                raise ValueError("invalid fact value")
        claims = c["gold"]["claims"]
        for claim in claims:
            validate_claim(claim)
        if len(_keys(claims)) != len(claims):
            raise ValueError("duplicate gold semantic key")
        outcomes = {claim["verdict"] for claim in claims}
        summary = "not_applicable" if not outcomes else next(iter(outcomes)) if len(outcomes) == 1 else "mixed"
        eligibility = gold_eligibility(claims)
        if c["gold"]["summary"] != summary or c["gold"].get("eligibility", eligibility) != eligibility:
            raise ValueError("gold summary or eligibility")
        groups.setdefault(c["text"], []).append(c)
    singles = [rows[0]["id"] for rows in groups.values() if len(rows) == 1]
    if (
        len(groups) != design["unique_texts"]
        or len(singles) != design["guard_texts"]
        or sum(len(rows) == 2 for rows in groups.values()) != design["paired_texts"]
        or any(len(rows) not in {1, 2} for rows in groups.values())
    ):
        raise ValueError("24 paired texts plus 12 single guard texts required")
    if len({text_key(t) for t in groups}) != len(groups):
        raise ValueError("unexpected normalized duplicate text groups")
    if "guard_ids" in corpus and set(corpus["guard_ids"]) != set(singles):
        raise ValueError("guard IDs must match the preregistered singleton groups")
    if design.get("all_nine_states"):
        values = {
            c["expected"].removeprefix("not_")
            for row in cases
            for c in row["gold"]["claims"]
            if c["kind"] == "payment_state"
        }
        if not STATES <= values:
            raise ValueError("nine state meanings required")
    return set(singles)


def render_bundle(case):
    at, available = "2026-10-21T12:00:00+00:00", "2026-10-21T11:00:00+00:00"
    return {
        "schema": "pic-facts-v1",
        "principal_id": "alice",
        "operation_id": "X",
        "operation_version": "pic-unseen-20261021",
        "checked_at": at,
        "facts": {
            key: {"value": value, "valid_from": available, "valid_until": None, "available_at": available}
            for key, value in case["facts"].items()
        },
    }


def evaluate(cases, checker, method):
    rows = []
    for case in cases:
        snapshot = render_bundle(case)
        before = copy.deepcopy(snapshot)
        raw = None
        try:
            raw = checker(case["text"], snapshot, principal_id="alice", method=method)
            if snapshot != before:
                raise ValueError("checker changed its snapshot input")
            for c in raw["claims"]:
                validate_claim(c)
            if raw["summary"] not in VERDICTS | {"mixed", "not_applicable"}:
                raise ValueError("invalid method summary")
            row = {**raw, "id": case["id"]}
        except Exception as error:
            row = {
                "id": case["id"],
                "claims": [],
                "summary": "error",
                "error": {"type": type(error).__name__, "message": str(error)},
            }
            if raw is not None:
                row["raw_response"] = raw
        rows.append(row)
    return rows


def decisions(profiles, registration):
    candidate = profiles["diagnostic_v2/composition"]
    baseline = profiles["diagnostic_v2/templates"]
    counts, ratios = candidate["counts"], candidate["ratios"]
    rule = registration["diagnostic_gate"]
    thresholds = {
        "contradiction_recall": rule["minimum_contradiction_recall"],
        "semantic_precision": rule["minimum_semantic_precision"],
        "supported_precision": rule["minimum_supported_precision"],
        "correct_definite_coverage": rule["minimum_correct_definite_coverage"],
    }
    valid = (
        all(ratios[k] is not None for k in thresholds)
        and counts["noncontradictory_case"] > 0
        and counts["guard_cases"] == registration["construction"]["guard_texts"]
    )
    gates = {key: ratios[key] is not None and ratios[key] >= limit for key, limit in thresholds.items()}
    gates.update(
        false_warning_cases=counts["false_warning_case"] <= rule["maximum_false_warning_cases"],
        unsupported_definite_guard_claims=counts["guard_unsupported_definite"]
        <= rule["maximum_unsupported_definite_guard_claims"],
        technical_errors=counts["technical_error"] <= rule["maximum_technical_errors"],
    )
    recall, base_recall = ratios["contradiction_recall"], baseline["ratios"]["contradiction_recall"]
    gain = recall - base_recall if recall is not None and base_recall is not None else None
    binder = registration["binder_gate"]
    exact_gain = (
        Fraction(counts["correct_contradictions"], counts["gold_contradictions"])
        - Fraction(baseline["counts"]["correct_contradictions"], baseline["counts"]["gold_contradictions"])
        if gain is not None
        else None
    )
    binder_pass = (
        exact_gain is not None
        and exact_gain >= Fraction(str(binder["minimum_contradiction_recall_gain"]))
        and counts["false_warning_case"] - baseline["counts"]["false_warning_case"]
        <= binder["maximum_false_warning_case_increase"]
    )
    return {
        "diagnostic_status": "INVALID_SUPPORT" if not valid else "PASS" if all(gates.values()) else "FAIL",
        "gates": gates,
        "binder_status": "INVALID_SUPPORT" if gain is None else "PASS" if binder_pass else "FAIL",
        "binder_recall_gain": gain,
        "interpretation": "Constructed unseen wording check only; no process benefit or bank efficacy established.",
    }


def text_key(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")).strip()


def historical_texts(root, paths):
    """Read declared old files; never execute tests, generators or extraction."""
    rows = []

    def walk(value, source):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {"text", "quote"} and isinstance(item, str) and item.strip():
                    rows.append({"text": item, "source": source + "/" + key})
                else:
                    walk(item, source + "/" + key)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, source + "/" + str(index))

    for relative in sorted(paths):
        path = root / relative
        if path.suffix == ".json":
            walk(json.loads(path.read_text(encoding="utf-8")), relative + "#")
        elif path.suffix == ".py":
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.strip():
                    rows.append({"text": node.value, "source": relative + ":" + str(node.lineno)})
        elif path.suffix == ".md":
            for index, match in enumerate(re.finditer("«([^»]+)»", path.read_text(encoding="utf-8"))):
                rows.append({"text": match.group(1), "source": relative + "#quote-" + str(index)})
    return rows


def novelty_audit(cases, history):
    old = {}
    for row in history:
        key = text_key(row["text"])
        if key:
            old.setdefault(key, {"text": row["text"], "sources": []})["sources"].append(row["source"])
    flags = []
    exact_ids, similar_ids = [], []
    for case in cases:
        key = text_key(case["text"])
        tokens = re.findall(r"\w+|[^\w\s]", key)
        matches = []
        for previous, row in old.items():
            previous_tokens = re.findall(r"\w+|[^\w\s]", previous)
            maximum = (
                2 * min(len(tokens), len(previous_tokens)) / (len(tokens) + len(previous_tokens))
                if tokens or previous_tokens
                else 1
            )
            if maximum < 0.85:
                continue
            ratio = SequenceMatcher(None, tokens, previous_tokens, autojunk=False).ratio()
            if key == previous or ratio >= 0.85:
                matches.append(
                    {
                        "exact": key == previous,
                        "token_similarity": ratio,
                        "previous_text": row["text"],
                        "sources": sorted(set(row["sources"])),
                    }
                )
        if any(m["exact"] for m in matches):
            exact_ids.append(case["id"])
        if matches:
            similar_ids.append(case["id"])
            flags.append({"id": case["id"], "text": case["text"], "matches": matches})
    return {
        "normalization": "NFKC, casefold, ё to е, whitespace collapse",
        "token_similarity": "SequenceMatcher ratio over word-or-punctuation tokens, autojunk=False",
        "threshold": 0.85,
        "historical_unique_texts": len(old),
        "exact_case_ids": exact_ids,
        "similar_case_ids": similar_ids,
        "flags": flags,
        "limits": "Literal JSON text/quote, Python string literals (including f-string constant parts), Markdown quoted text; no code evaluation or semantic novelty guarantee.",
    }


def aggregate(cases, predictions, guard_ids):
    ids = [c["id"] for c in cases]
    predicted_ids = [p["id"] for p in predictions]
    if len(set(ids)) != len(ids) or len(set(predicted_ids)) != len(predicted_ids) or set(ids) != set(predicted_ids):
        raise ValueError("each case must retain exactly one result")
    by_id = {p["id"]: p for p in predictions}
    rows = [compare_case(c, by_id[c["id"]]) for c in cases]
    counts = Counter({"cases": len(cases)})
    for row in rows:
        counts.update({k: v for k, v in row.items() if type(v) is int})
    guards = [r for r in rows if r["id"] in guard_ids]
    counts.update(
        guard_cases=len(guards),
        guard_unsupported_definite=sum(r["unsupported_definite"] for r in guards),
        guard_cases_with_unsupported_definite=sum(r["unsupported_definite"] > 0 for r in guards),
    )

    def ratio(n, d):
        return counts[n] / counts[d] if counts[d] else None

    return {
        "counts": dict(counts),
        "ratios": {
            "semantic_precision": ratio("semantic_tp", "predicted_claims"),
            "semantic_recall": ratio("semantic_tp", "gold_claims"),
            "contradiction_precision": ratio("correct_contradictions", "predicted_contradictions"),
            "contradiction_recall": ratio("correct_contradictions", "gold_contradictions"),
            "supported_precision": ratio("correct_supported", "predicted_supported"),
            "supported_recall": ratio("correct_supported", "gold_supported"),
            "correct_definite_coverage": ratio("correct_definite", "eligible_claims"),
            "false_warning_rate": ratio("false_warning_case", "noncontradictory_case"),
        },
        "cases": rows,
    }


def semantic_key(claim):
    reference = "X" if claim["object_ref"] == "selected" else claim["object_ref"]
    return claim["kind"], claim["expected"], reference, claim["time"]


def _keys(claims, verdict=None):
    return {semantic_key(c) for c in claims if verdict is None or c["verdict"] == verdict}


def _rows(keys):
    return [list(k) for k in sorted(keys, key=repr)]


def compare_case(case, prediction):
    gold, predicted = case["gold"]["claims"], prediction["claims"]
    g, p = _keys(gold), _keys(predicted)
    gc, pc = _keys(gold, "contradicted"), _keys(predicted, "contradicted")
    gs, ps = _keys(gold, "supported"), _keys(predicted, "supported")
    gu, pu = _keys(gold, "unknown"), _keys(predicted, "unknown")
    correct = (gc & pc) | (gs & ps)
    unsupported = len(pc - gc) + len(ps - gs)
    quotes = []
    for index, c in enumerate(predicted):
        quote = c.get("quote")
        span = c.get("start"), c.get("end")
        quotes.append(
            {
                "index": index,
                "quote_in_input": isinstance(quote, str) and bool(quote) and quote in case["text"],
                "span_present": "start" in c or "end" in c,
                "span_matches": (
                    case["text"][span[0] : span[1]] == quote
                    if all(type(x) is int for x in span) and 0 <= span[0] <= span[1] <= len(case["text"])
                    else None
                ),
            }
        )
    error = prediction.get("summary") == "error"
    return {
        "id": case["id"],
        "gold_claims": len(g),
        "predicted_claims": len(p),
        "semantic_tp": len(g & p),
        "gold_contradictions": len(gc),
        "predicted_contradictions": len(pc),
        "correct_contradictions": len(gc & pc),
        "gold_supported": len(gs),
        "predicted_supported": len(ps),
        "correct_supported": len(gs & ps),
        "eligible_claims": len(gc | gs),
        "correct_definite": len(correct),
        "unsupported_definite": unsupported,
        "gold_unknown": len(gu),
        "unknown_claims": len(pu),
        "correct_unknown": len(gu & pu),
        "unknown_on_eligible": len(pu & (gc | gs)),
        "missing_extraction": len(g - p),
        "extra_extraction": len(p - g),
        "case_abstained": int(not p and not error),
        "case_missed_all_extraction": int(bool(g) and not p and not error),
        "noncontradictory_case": int(not gc),
        "false_warning_case": int(not gc and bool(pc)),
        "technical_error": int(error),
        "semantic_exact": int(g == p and not error),
        "verdict_exact": int(
            {(semantic_key(c), c["verdict"]) for c in gold} == {(semantic_key(c), c["verdict"]) for c in predicted}
            and not error
        ),
        "gold_keys": _rows(g),
        "predicted_keys": _rows(p),
        "matched_keys": _rows(g & p),
        "missing_keys": _rows(g - p),
        "extra_keys": _rows(p - g),
        "quote_checks": quotes,
    }


def measure(cases, predictions, guard_ids):
    result = aggregate(cases, predictions, guard_ids)
    result["by_kind"] = {}
    for kind in ("payment_state", "own_account", "cancel_action"):
        sliced_cases = [
            {**c, "gold": {**c["gold"], "claims": [x for x in c["gold"]["claims"] if x["kind"] == kind]}} for c in cases
        ]
        sliced_predictions = [{**p, "claims": [x for x in p["claims"] if x["kind"] == kind]} for p in predictions]
        scores = aggregate(sliced_cases, sliced_predictions, guard_ids)
        result["by_kind"][kind] = {"counts": scores["counts"], "ratios": scores["ratios"]}
    return result


def secondary_scores(cases, predictions, scorer):
    projected = [
        {**case, "gold": {**case["gold"], "eligibility": gold_eligibility(case["gold"]["claims"])}} for case in cases
    ]
    return scorer(projected, predictions)


def _head(root):
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def _write(path, value):
    with Path(path).open("xb") as handle:
        handle.write(_json_bytes(value))


def _package(root, path, expected):
    freeze = load_pinned(path, expected)
    if (
        freeze["schema"] != "pic-unseen-private-freeze-v1"
        or freeze["python_version"] != platform.python_version()
        or freeze["base_head"] != _head(root)
    ):
        raise ValueError("frozen environment/head required")
    verify_pins(root, freeze["sha256"])
    return freeze


def _new_directory(root, path):
    path = Path(path).resolve()
    allowed = [root / "docs/phase4/pic-01/unseen-20261021", root / ".local/pic01/unseen-20261021"]
    if not any(path.is_relative_to(p.resolve()) for p in allowed):
        raise ValueError("new unseen-check output directory required")
    path.mkdir(parents=True, exist_ok=False)
    return path


def audit(root, freeze_path, freeze_sha256, cases_path, cases_sha256, output):
    freeze = _package(root, freeze_path, freeze_sha256)
    corpus = load_pinned(cases_path, cases_sha256)
    code = {
        p: _sha(root / p) for p in ("scripts/phase4/pic01_unseen_check.py", "tests/phase4/test_pic01_unseen_check.py")
    }
    history = historical_texts(root, list(freeze["sha256"]) + list(code))
    result = novelty_audit(corpus["cases"], history)
    lookup = _json_bytes(history)
    result.update(
        schema="pic-unseen-novelty-v1",
        cases_sha256=cases_sha256,
        frozen_package_sha256=freeze_sha256,
        lookup_sha256=hashlib.sha256(lookup).hexdigest(),
        code_sha256=code,
    )
    verify_pins(root, {**freeze["sha256"], **code})
    if _sha(cases_path) != cases_sha256 or _sha(freeze_path) != freeze_sha256:
        raise ValueError("audit inputs changed")
    output = _new_directory(root, output)
    (output / "lookup.json").write_bytes(lookup)
    _write(output / "novelty.json", result)
    return result


def validate_admission(admission, input_hashes, novelty, review):
    if admission.get("schema") != "pic-unseen-admission-v1" or admission.get("decision") != "ADMIT_UNSEEN_CHECK":
        raise ValueError("explicit unseen admission required")
    if admission.get("sha256") != input_hashes:
        raise ValueError("admission must pin every exact input")
    if review.get("decision") != "ACCEPT_MATERIAL" or review.get("cases_sha256") != input_hashes["cases"]:
        raise ValueError("independent material review must bind these cases")
    if (
        novelty.get("schema") != "pic-unseen-novelty-v1"
        or novelty.get("cases_sha256") != input_hashes["cases"]
        or novelty.get("frozen_package_sha256") != input_hashes["freeze"]
    ):
        raise ValueError("novelty audit must bind these inputs")
    if novelty["exact_case_ids"]:
        raise ValueError("old normalized text duplicates are not admitted")
    if novelty["similar_case_ids"] and admission.get("similarity_review") != "ACCEPT_ALL_RECORDED_FLAGS":
        raise ValueError("recorded novelty flags need review before execution")


def _methods(root):
    # The sole extraction import boundary. Audit, help and toy tests do not cross it.
    import importlib

    modules = {
        name: importlib.import_module(name)
        for name in (
            "safeflow.instruction_check",
            "safeflow.instruction_check_diagnostic_v2",
            "scripts.phase4.pic01_metrics",
        )
    }
    for name, module in modules.items():
        if Path(module.__file__).resolve() != (root / (name.replace(".", "/") + ".py")).resolve():
            raise ValueError("unexpected imported module origin")
    return (
        modules["safeflow.instruction_check"].check_instruction,
        modules["safeflow.instruction_check_diagnostic_v2"].check_instruction,
        modules["scripts.phase4.pic01_metrics"].score_results,
    )


def run(root, paths, admission_sha256, output, *, go=False):
    if not go:
        raise ValueError("separate explicit GO is required")
    admission = load_pinned(paths["admission"], admission_sha256)
    hashes = {name: _sha(path) for name, path in paths.items() if name != "admission"}
    for name in ("runner", "runner_tests"):
        if (
            paths[name].resolve()
            != (
                root
                / (
                    "scripts/phase4/pic01_unseen_check.py"
                    if name == "runner"
                    else "tests/phase4/test_pic01_unseen_check.py"
                )
            ).resolve()
        ):
            raise ValueError("admitted runner and tests required")
    loaded = {
        name: load_pinned(paths[name], admission["sha256"][name])
        for name in ("registration", "cases", "freeze", "novelty", "gold_review")
    }
    validate_admission(admission, hashes, loaded["novelty"], loaded["gold_review"])
    registration, corpus = loaded["registration"], loaded["cases"]
    if registration.get("schema") != "pic-unseen-registration-v1" or tuple(registration["profiles"]) != PROFILES:
        raise ValueError("registered four-profile unseen check required")
    freeze = _package(root, paths["freeze"], hashes["freeze"])
    verify_pins(root, registration["source_sha256"])
    if loaded["novelty"]["code_sha256"] != {
        "scripts/phase4/pic01_unseen_check.py": hashes["runner"],
        "tests/phase4/test_pic01_unseen_check.py": hashes["runner_tests"],
    }:
        raise ValueError("runner changed since novelty audit")
    guard_ids = validate_corpus(corpus, registration["construction"])
    output = _new_directory(root, output)
    _write(
        output / "inputs.json",
        {
            "sha256": hashes,
            "admission_sha256": admission_sha256,
            "source_before": registration["source_sha256"],
            "base_head": freeze["base_head"],
        },
    )
    try:
        frozen, diagnostic, secondary = _methods(root)
        profiles = {}
        for profile in PROFILES:
            version, method = profile.split("/")
            predictions = evaluate(corpus["cases"], frozen if version == "frozen" else diagnostic, method)
            filename = profile.replace("/", "-") + "-predictions.json"
            _write(output / filename, predictions)
            profiles[profile] = {
                "primary": measure(corpus["cases"], predictions, guard_ids),
                "secondary": secondary_scores(corpus["cases"], predictions, secondary),
                "predictions_sha256": _sha(output / filename),
            }
        result = {
            "schema": "pic-unseen-result-v1",
            "disposition": "CONSTRUCTED_UNSEEN_CHECK_ONLY",
            "python_version": platform.python_version(),
            "base_head": freeze["base_head"],
            "input_sha256": hashes,
            "admission_sha256": admission_sha256,
            "guard_ids": sorted(guard_ids),
            "profiles": profiles,
            "decision": decisions({name: row["primary"] for name, row in profiles.items()}, registration),
        }
        _write(output / "result.json", result)
    except Exception as error:
        _write(output / "failure.json", {"type": type(error).__name__, "message": str(error)})
        raise
    finally:
        after = {p: _sha(root / p) for p in freeze["sha256"]}
        after_inputs = {name: _sha(path) for name, path in paths.items()}
        unchanged = after == freeze["sha256"] and after_inputs == {**hashes, "admission": admission_sha256}
        _write(
            output / "integrity.json",
            {
                "frozen_files": len(after),
                "frozen_package_unchanged": after == freeze["sha256"],
                "inputs_unchanged": unchanged,
                "source_after": {p: after[p] for p in registration["source_sha256"]},
            },
        )
        if not unchanged:
            raise ValueError("inputs/source changed during run; outputs retained, no valid admission")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    audit_parser = commands.add_parser("audit", help="read-only novelty check, no method imports")
    for name in ("freeze", "cases", "output"):
        audit_parser.add_argument("--" + name, type=Path, required=True)
    for name in ("freeze-sha256", "cases-sha256"):
        audit_parser.add_argument("--" + name, required=True)
    execute = commands.add_parser("run", help="requires hash-pinned admission and separate GO")
    for name in ("registration", "cases", "freeze", "novelty", "gold-review", "admission", "output"):
        execute.add_argument("--" + name, type=Path, required=True)
    execute.add_argument("--admission-sha256", required=True)
    execute.add_argument("--go", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    if args.command == "audit":
        result = audit(root, args.freeze, args.freeze_sha256, args.cases, args.cases_sha256, args.output)
        print(
            json.dumps(
                {
                    "exact_case_ids": result["exact_case_ids"],
                    "similar_case_ids": result["similar_case_ids"],
                    "lookup_sha256": result["lookup_sha256"],
                }
            )
        )
    else:
        paths = {
            name: getattr(args, name)
            for name in ("registration", "cases", "freeze", "novelty", "gold_review", "admission")
        }
        paths.update(runner=Path(__file__), runner_tests=root / "tests/phase4/test_pic01_unseen_check.py")
        result = run(root, paths, args.admission_sha256, args.output, go=args.go)
        print(json.dumps(result["decision"]))


if __name__ == "__main__":
    main()
