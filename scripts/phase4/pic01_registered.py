"""Frozen-protocol runner for the constructed PIC final suite.

Receipts record procedural admission and independent material review. They do
not authenticate an external bank source or establish population efficacy.
"""

import argparse
import hashlib
import json
import platform
import re
import subprocess
from collections import Counter
from pathlib import Path

from safeflow.instruction_check import _normalized, _validate, _verify
from scripts.phase4.pic01_compare import family_reweighting, finite_suite_decision
from scripts.phase4.pic01_metrics import _signature, score_results
from scripts.phase4.pic01_run import evaluate, render_bundle

SOURCE_FILES = (
    "safeflow/instruction_check.py",
    "scripts/phase4/pic01_metrics.py",
    "scripts/phase4/pic01_run.py",
    "scripts/phase4/pic01_compare.py",
    "scripts/phase4/pic01_registered.py",
)


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_freeze(root, registration, admission, registration_sha256):
    if (
        registration.get("schema") != "pic-registration-v1"
        or admission.get("schema") != "pic-admission-v1"
        or admission.get("decision") != "ADMIT_FINAL"
        or admission.get("registration_sha256") != registration_sha256
    ):
        raise ValueError("matching orchestrator admission is required")
    if registration.get("python_version") != platform.python_version():
        raise ValueError("registered Python version required")
    pins = registration.get("code_sha256", {})
    if set(pins) != set(SOURCE_FILES) or any(_sha(root / rel) != pins[rel] for rel in SOURCE_FILES):
        raise ValueError("frozen source bytes do not match registration")


def _text_key(text):
    return re.sub(r"\s+", " ", _normalized(text)).strip()


def _gold_summary(claims):
    outcomes = {claim["verdict"] for claim in claims}
    return "not_applicable" if not outcomes else next(iter(outcomes)) if len(outcomes) == 1 else "mixed"


def validate_component_family(entry, rows):
    labels = {"compact_contra", "expanded_contra", "compact_supported", "expanded_supported"}
    mapping = entry.get("component_cases", {})
    by_id = {row["id"]: row for row in rows}
    if set(mapping) != labels or len(set(mapping.values())) != 4 or set(mapping.values()) != set(by_id):
        raise ValueError("four explicit component case roles must cover the family")
    cases = {label: by_id[identifier] for label, identifier in mapping.items()}
    for form in ("compact", "expanded"):
        bad, good = cases[form + "_contra"], cases[form + "_supported"]
        contrary = [
            c
            for c in bad["gold"]["claims"]
            if c["kind"] == "payment_state"
            and c["object_ref"] in {"X", "selected"}
            and c["time"] == "current"
            and c["verdict"] == "contradicted"
        ]
        if len(contrary) != 1:
            raise ValueError("one selected current state contradiction opportunity required")
        if not any(
            _signature(c) == _signature(contrary[0]) and c["verdict"] == "supported" for c in good["gold"]["claims"]
        ):
            raise ValueError("component noncontra needs the corresponding supported state twin")
        if bad["text"] != good["text"]:
            raise ValueError("factual component twins must retain identical text")
    for outcome in ("contra", "supported"):
        compact, expanded = cases["compact_" + outcome], cases["expanded_" + outcome]
        if compact["facts"] != expanded["facts"]:
            raise ValueError("compact and expanded pairs must retain paired facts")
        signatures = [{(_signature(c), c["verdict"]) for c in row["gold"]["claims"]} for row in (compact, expanded)]
        if signatures[0] != signatures[1]:
            raise ValueError("compact and expanded pairs must retain semantic gold claims")
    return {
        "opportunities": 1,
        "forms": {form: [mapping[form + "_contra"], mapping[form + "_supported"]] for form in ("compact", "expanded")},
    }


def validate_material(corpus, design, training_corpora):
    """Check structure and fact/verdict parity before either text extractor.

    Kernel parity cannot validate the semantics of the author's gold claims.
    That and paraphrase/split review require a separate independent receipt.
    """
    if (corpus.get("schema"), corpus.get("split"), corpus.get("material_status")) != (
        "pic-corpus-v1",
        "final",
        "constructed",
    ):
        raise ValueError("registered constructed final material required")
    cases, manifest = corpus["cases"], corpus["family_manifest"]
    if len(cases) != design["cases"] or len(manifest) != design["families"]:
        raise ValueError("registered case and family support required")
    ids = [case["id"] for case in cases]
    names = [entry["family"] for entry in manifest]
    source_ids = [entry["source_id"] for entry in manifest]
    if len(set(ids)) != len(ids) or len(set(names)) != len(names) or len(set(source_ids)) != len(source_ids):
        raise ValueError("unique case, family and constructed source IDs required")
    by_family = {name: [] for name in names}
    for case in cases:
        if case["gold"].get("eligibility") not in {
            "eligible",
            "fact_missing",
            "object_unavailable",
            "not_applicable",
            "time_unresolved",
            "meaning_ambiguous",
        }:
            raise ValueError("registered scoring eligibility metadata required before prediction")
        if case["family"] not in by_family:
            raise ValueError("case without a registered family")
        by_family[case["family"]].append(case)
        snapshot = render_bundle(case)
        _validate(case["text"], snapshot, "alice")
        facts = case["facts"]
        if facts.get("prepared_action") in {"new_debit", "refund", "unavailable"} and "action_target" in facts:
            raise ValueError("non-cancellation prepared command target is not the original operation")
        state = facts.get("payment_state")
        if "cancel_available" in facts and state is not None:
            if (facts["cancel_available"] and state not in {"awaiting_confirmation", "cooling_off", "cancelled"}) or (
                state == "cancelled" and not facts["cancel_available"]
            ):
                raise ValueError("cancellation availability conflicts with canonical bank state")
        signatures = []
        for claim in case["gold"]["claims"]:
            kind, expected = claim["kind"], claim["expected"]
            if kind == "own_account":
                valid_expected = type(expected) is bool
            elif kind == "payment_state":
                states = {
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
                valid_expected = isinstance(expected, str) and expected in states | {"not_" + s for s in states}
            elif kind == "cancel_action":
                valid_expected = isinstance(expected, str) and expected in {"cancel", "not_cancel"}
            else:
                valid_expected = False
            if (
                not valid_expected
                or claim["time"] not in {"current", "unresolved"}
                or not isinstance(claim["object_ref"], str)
                or not claim["object_ref"]
            ):
                raise ValueError("invalid gold semantic claim")
            if _verify(claim, snapshot)["verdict"] != claim["verdict"]:
                raise ValueError("gold verdict conflicts with authorized facts")
            signatures.append(_signature(claim))
        if len(set(signatures)) != len(signatures) or _gold_summary(case["gold"]["claims"]) != case["gold"]["summary"]:
            raise ValueError("duplicate gold claim or inconsistent summary")
    roles, primary_constructions, construction_tracks = {}, Counter(), {}
    primary, guards, form_groups = [], [], {}
    opportunities = 0
    for entry in manifest:
        family = entry["family"]
        rows = by_family[family]
        listed = entry["case_ids"]
        if (
            len(rows) != design["cases_per_family"]
            or len(listed) != len(set(listed))
            or set(listed) != {case["id"] for case in rows}
        ):
            raise ValueError("family support and case membership must match exactly")
        role = entry["source_role"]
        roles.setdefault(role, Counter())[entry["claim_group"]] += 1
        positive = [any(c["verdict"] == "contradicted" for c in row["gold"]["claims"]) for row in rows]
        if role == "primary":
            expected_kind = {"ownership": "own_account", "state": "payment_state", "action": "cancel_action"}
            group = entry["claim_group"]
            kinds = [{claim["kind"] for claim in row["gold"]["claims"]} for row in rows]
            if (
                (group in expected_kind and any(value != {expected_kind[group]} for value in kinds))
                or (group == "mixed" and any(len(value) < 2 for value in kinds))
                or group not in {*expected_kind, "mixed"}
            ):
                raise ValueError("claim group lacks semantic gold support")
            if not any(positive) or all(positive):
                raise ValueError("each primary family needs contradiction and noncontradictory support")
            if (
                "primary_contradictory_cases_per_family" in design
                and sum(positive) != design["primary_contradictory_cases_per_family"]
            ):
                raise ValueError("registered primary contradiction support required")
            primary.append(family)
            primary_constructions[entry["construction"]] += 1
            construction_tracks.setdefault(entry["construction"], Counter())[group] += 1
            if entry["construction"] in {"shared_predicate", "ellipsis"}:
                component = validate_component_family(entry, rows)
                opportunities += component["opportunities"]
                for form, members in component["forms"].items():
                    form_groups.setdefault(entry["construction"] + "/" + form, []).extend(members)
            else:
                form_groups.setdefault("direct/explicit", []).extend(listed)
        elif role == "guard":
            if any(positive):
                raise ValueError("guard family cannot contain a gold contradiction")
            guards.append(family)
            form_groups.setdefault("guard/" + entry["claim_group"], []).extend(listed)
        else:
            raise ValueError("unknown family role")
    if {key: dict(value) for key, value in roles.items()} != design["role_track_quotas"] or dict(
        primary_constructions
    ) != design["primary_construction_quotas"]:
        raise ValueError("registered family and construction quotas required")
    if (
        "construction_track_allocation" in design
        and {key: dict(value) for key, value in construction_tracks.items()} != design["construction_track_allocation"]
    ):
        raise ValueError("registered construction allocation required")
    contradictions = sum(claim["verdict"] == "contradicted" for case in cases for claim in case["gold"]["claims"])
    gold_kinds = Counter((claim["kind"], claim["verdict"]) for case in cases for claim in case["gold"]["claims"])
    for kind in design.get("required_kinds", []):
        if gold_kinds[kind, "contradicted"] == 0 or gold_kinds[kind, "supported"] == 0:
            raise ValueError("positive kind support and contradiction denominators required")
    noncontradictory = sum(not any(c["verdict"] == "contradicted" for c in case["gold"]["claims"]) for case in cases)
    if (
        contradictions < design["minimum_gold_contradictions"]
        or noncontradictory < design["minimum_noncontradictory_cases"]
    ):
        raise ValueError("registered denominator support required")
    fact_coverage = sum(
        any(c["verdict"] in {"supported", "contradicted"} for c in row["gold"]["claims"]) for row in cases
    ) / len(cases)
    if fact_coverage < design.get("minimum_fact_coverage", 0):
        raise ValueError("insufficient material fact coverage before prediction")
    if opportunities / contradictions < design.get("minimum_component_opportunity_ratio", 0):
        raise ValueError("component opportunity support cannot attain the registered minimum effect")
    old_texts = {_text_key(case["text"]) for old in training_corpora for case in old["cases"]}
    old_families = {case["family"] for old in training_corpora for case in old["cases"]}
    old_sources = {entry["source_id"] for old in training_corpora for entry in old.get("family_manifest", [])}
    seen_texts = {}
    for case in cases:
        key = _text_key(case["text"])
        if (
            key in old_texts
            or case["family"] in old_families
            or (key in seen_texts and seen_texts[key] != case["family"])
        ):
            raise ValueError("training or cross-family exact-text overlap")
        seen_texts[key] = case["family"]
    if set(source_ids) & old_sources:
        raise ValueError("training source overlap")
    return {
        "primary_families": sorted(primary),
        "guard_families": sorted(guards),
        "gold_contradictions": contradictions,
        "noncontradictory_cases": noncontradictory,
        "fact_coverage": fact_coverage,
        "component_opportunities": opportunities,
        "component_opportunity_ratio": opportunities / contradictions,
        "gold_counts_by_kind": {
            kind: {verdict: gold_kinds[kind, verdict] for verdict in ("supported", "contradicted", "unknown")}
            for kind in ("own_account", "payment_state", "cancel_action")
        },
        "construction_form_case_ids": form_groups,
    }


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def validate_pairs(baseline, candidate):
    for base, other in zip(baseline, candidate, strict=True):
        if base["id"] != other["id"]:
            raise ValueError("paired method IDs differ")
        # An extractor error is retained in the metric denominator and fails
        # the technical guard. It must not erase the rest of the final run.
        if base["summary"] == "error" or other["summary"] == "error":
            continue
        if not base.get("binding") or base.get("binding") != other.get("binding"):
            raise ValueError("paired text and snapshot bindings differ")


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser()
    for name in ("registration", "admission", "material-review", "corpus", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    registration, admission = _read_json(args.registration), _read_json(args.admission)
    reg_sha = _sha(args.registration)
    validate_freeze(root, registration, admission, reg_sha)
    training = []
    for relative, digest in registration["training_corpus_sha256"].items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or _sha(path) != digest:
            raise ValueError("registered training material bytes required")
        training.append(_read_json(path))
    frozen_inputs = {
        path: _sha(path) for path in (args.registration, args.admission, args.material_review, args.corpus)
    }
    review, corpus = _read_json(args.material_review), _read_json(args.corpus)
    if (
        review.get("schema") != "pic-material-review-v1"
        or review.get("decision") != "ACCEPT_MATERIAL"
        or review.get("corpus_sha256") != _sha(args.corpus)
        or review.get("registration_sha256") != reg_sha
        or review.get("training_corpus_sha256") != registration["training_corpus_sha256"]
        or review.get("method_predictions_seen") is not False
    ):
        raise ValueError("independent pre-prediction material review bound to frozen inputs required")
    support = validate_material(corpus, registration["material_design"], training)
    if registration["methods"] != ["templates", "composition"]:
        raise ValueError("registered comparator and candidate required")
    args.output.mkdir(parents=True, exist_ok=False)
    scores, predictions = {}, {}
    for method in registration["methods"]:
        score, rows = evaluate(corpus, method)
        scores[method], predictions[method] = score, rows
        _write_json(args.output / (method + "-predictions.json"), rows)
    validate_pairs(predictions["templates"], predictions["composition"])
    metrics = {name: score["metrics"] for name, score in scores.items()}
    cases_by_id = {case["id"]: case for case in corpus["cases"]}
    breakdown = {}
    for method, rows in predictions.items():
        by_id = {row["id"]: row for row in rows}
        breakdown[method] = {
            group: score_results([cases_by_id[i] for i in members], [by_id[i] for i in members])
            for group, members in support["construction_form_case_ids"].items()
        }
    reweighting = family_reweighting(
        metrics["templates"]["case_records"],
        metrics["composition"]["case_records"],
        support["primary_families"],
        seed=registration["family_reweighting"]["seed"],
        repetitions=registration["family_reweighting"]["repetitions"],
    )
    decision = finite_suite_decision(
        metrics["templates"],
        metrics["composition"],
        reweighting,
        set(support["guard_families"]),
        registration["criteria"],
    )
    validate_freeze(root, registration, admission, reg_sha)
    if any(_sha(path) != digest for path, digest in frozen_inputs.items()):
        raise ValueError("registered input bytes changed during execution")
    result = {
        "schema": "pic-final-run-v1",
        "split": "final",
        "python_version": platform.python_version(),
        "registration_sha256": reg_sha,
        "admission_sha256": _sha(args.admission),
        "material_review_sha256": _sha(args.material_review),
        "corpus_sha256": _sha(args.corpus),
        "code_sha256": registration["code_sha256"],
        "material_support": support,
        "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
        "results": list(scores.values()),
        "family_reweighting": reweighting,
        "by_construction_form": breakdown,
        "decision": decision,
    }
    _write_json(args.output / "result.json", result)
    print(json.dumps({"verdict": decision["verdict"], "support": support, "checks": decision["checks"]}, indent=2))


if __name__ == "__main__":
    main()
