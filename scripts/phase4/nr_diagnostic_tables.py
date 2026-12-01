"""Complete descriptive lawful-analogue coverage from saved NR-02 artifacts only."""

import argparse
import csv
import hashlib
import importlib
import json
import sys
import time
from pathlib import Path

import numpy as np

HELPER_SHA256 = "6bf32ab1b01a03c77b7c8889267c2c88e42c7c16bf3a3d90245746c07c950f3a"
# Bound to the separate supplement registration captured before postprocessing.
NR02_MANIFEST_SHA256 = "388de9bc81c164e226558b7904b4e7ca5c7a60d2cfa1fd39c616197b7598a21e"
ANCHORS = {
    "registration.json": "d3a3553d17f9dc5cebb86a899d8c5beb798758e7f4220c60ab9c76a819829135",
    "protocol.json": "266251128b3c87408c359df514e19d152a76efc51be97afb12de9e1b58b3e030",
    "selection.json": "e4ddfe86127b4df564cf77f4f5d09f123a5cec7290c86f13c072c30796be1e76",
    "results.json": "07eeb96f50586976920fb4502743d52ec5f7a5946bb22412fdea95099edbd543",
}


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inside(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("manifest_path_escape")
    return path


def verify_hashes(root, files):
    for name, expected in files.items():
        path = inside(root, name)
        if not path.is_file() or digest(path) != expected:
            raise ValueError("input_hash_mismatch:" + name)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    with Path(path).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def arrays(path):
    with np.load(path, allow_pickle=False) as saved:
        return {name: saved[name] for name in saved.files}


def lawful_cohort(data, scores, action, mask):
    """Use eligible lawful instructions and eligible owners as FP denominators."""
    mask = np.asarray(mask, dtype=bool)
    if mask.shape != data["y"].shape or np.any(mask & data["y"].astype(bool)):
        raise ValueError("lawful_cohort_contains_fraud_or_wrong_shape")
    eligible = mask & data["eligible"]
    flagged = eligible & (action > 0)
    rows = int(eligible.sum())
    owners = len(np.unique(data["owner"][eligible]))
    affected = len(np.unique(data["owner"][flagged]))
    return dict(
        lawful_rows=int(mask.sum()),
        eligible_rows=rows,
        ineligible_rows=int((mask & ~data["eligible"]).sum()),
        false_interventions=int(flagged.sum()),
        fp_per1000=1000 * int(flagged.sum()) / rows if rows else None,
        eligible_owners=owners,
        affected_owners=affected,
        affected_owners_per1000=1000 * affected / owners if owners else None,
        scores=score_stats(scores[eligible]),
    )


def score_stats(values):
    return dict(
        rows=len(values),
        min=float(values.min()) if len(values) else None,
        median=float(np.median(values)) if len(values) else None,
        max=float(values.max()) if len(values) else None,
    )


def validate_alignment(data, saved_scores, action):
    """Reject mismatched instruction/owner identities or order before joining rows."""
    if set(saved_scores) != {"score", "owner", "instruction"}:
        raise ValueError("saved_score_schema_mismatch")
    rows = data["y"].shape
    if (
        action.shape != rows
        or any(value.shape != rows for value in saved_scores.values())
        or any(data[key].shape != rows for key in ("instruction", "owner", "eligible"))
    ):
        raise ValueError("saved_score_row_count_mismatch")
    for field in ("instruction", "owner"):
        if not np.array_equal(data[field], saved_scores[field]):
            raise ValueError("saved_score_" + field + "_alignment_mismatch")
    if not np.isfinite(saved_scores["score"]).all() or np.any(
        (saved_scores["score"] < 0) | (saved_scores["score"] > 1)
    ):
        raise ValueError("invalid_saved_scores")
    if not np.isin(action, [0, 1]).all() or np.any((action > 0) & ~data["eligible"]):
        raise ValueError("saved_verify_action_contract_mismatch")
    if len(np.unique(data["instruction"])) != len(data["y"]):
        raise ValueError("saved_instruction_not_unique")
    return True


def cohort_tables(data, scores, action, categories, group):
    """Partition lawful rows by owner truth, keeping fraud-owner lawful rows explicit."""
    owners = set(int(owner) for owner in np.unique(data["owner"]))
    if owners != set(categories):
        raise ValueError("private_category_owner_coverage_mismatch")
    lawful = ~data["y"].astype(bool)
    urgent = [owner for owner, category in categories.items() if category["scenario"] == 0 and category["urgent"]]
    regular = [owner for owner, category in categories.items() if category["scenario"] == 0 and not category["urgent"]]
    fraud_owners = [owner for owner, category in categories.items() if category["scenario"] > 0]
    masks = dict(
        lawful_owner_urgent=lawful & np.isin(data["owner"], urgent),
        lawful_owner_regular=lawful & np.isin(data["owner"], regular),
        fraud_owner_lawful_rows=lawful & np.isin(data["owner"], fraud_owners),
        all_lawful=lawful,
    )
    partition = sum(mask.astype(int) for key, mask in masks.items() if key != "all_lawful")
    if not np.array_equal(partition, lawful.astype(int)):
        raise ValueError("lawful_cohort_partition_mismatch")
    positions = np.array([int(str(value).rsplit("-", 1)[1]) for value in data["instruction"]])
    rows = []
    for phase, phase_mask in (
        ("all20", np.ones(len(lawful), dtype=bool)),
        ("target_j10_12", np.isin(positions, [10, 11, 12])),
    ):
        for name, mask in masks.items():
            rows.append(
                dict(group=group, phase=phase, cohort=name, **lawful_cohort(data, scores, action, mask & phase_mask))
            )
    fraud_rows = []
    app_cells = [("app_no_shift", True, None), ("app_shift", False, None)]
    app_cells.extend(
        ("app_" + ("no_shift" if no_shift else "shift") + "_" + ("urgent" if urgent else "regular"), no_shift, urgent)
        for no_shift in (True, False)
        for urgent in (True, False)
    )
    for name, no_shift, urgent in app_cells:
        app_owners = [
            owner
            for owner, category in categories.items()
            if category["scenario"] == 1
            and category["app_no_shift"] == no_shift
            and (urgent is None or category["urgent"] == urgent)
        ]
        mask = data["y"].astype(bool) & np.isin(data["owner"], app_owners)
        indices = np.flatnonzero(mask)
        cases, first = np.unique(data["case"][mask], return_index=True)
        first_detected = int((action[indices[first]] > 0).sum())
        detected = int((mask & (action > 0)).sum())
        fraud_rows.append(
            dict(
                group=group,
                cohort=name,
                fraud_rows=int(mask.sum()),
                eligible_rows=int((mask & data["eligible"]).sum()),
                ineligible_rows=int((mask & ~data["eligible"]).sum()),
                detected=detected,
                missed=int(mask.sum()) - detected,
                recall=detected / int(mask.sum()) if mask.any() else None,
                cases=len(cases),
                first_detected_cases=first_detected,
                first_case_recall=first_detected / len(cases) if len(cases) else None,
                scores=score_stats(scores[mask]),
                eligible_scores=score_stats(scores[mask & data["eligible"]]),
            )
        )
    return dict(lawful=rows, fraud=fraud_rows)


def run(archive, nr02, output):
    started = time.monotonic()
    archive, nr02, output = Path(archive).resolve(), Path(nr02).resolve(), Path(output).resolve()
    if any(output.is_relative_to(source) or source.is_relative_to(output) for source in (archive, nr02)):
        raise ValueError("output_overlaps_inputs")
    if output.exists() and any(output.iterdir()):
        raise ValueError("output_not_empty")
    manifest_hash = digest(nr02 / "manifest.json")
    if manifest_hash != NR02_MANIFEST_SHA256:
        raise ValueError("trusted_nr02_manifest_mismatch")
    manifest = read(nr02 / "manifest.json")
    verify_hashes(nr02, manifest["files"])
    if "summary.json" not in manifest["files"] or "provenance-before.json" not in manifest["files"]:
        raise ValueError("nr02_manifest_incomplete")
    summary, provenance = read(nr02 / "summary.json"), read(nr02 / "provenance-before.json")
    if (
        summary["status"] != "complete_diagnostic_pass"
        or summary["fits"] != 0
        or summary["models_scored"] != ["M3-0"]
        or summary["scored_groups"] != 30
        or summary["scored_rows"] != 1800000
        or summary["reconstructed_groups"] != 12
        or not summary["historical_hashes_unchanged"]
        or summary["final_opened"]
        or summary["selection_changed"]
        or summary["after_hashes"] != provenance["before_hashes"]
    ):
        raise ValueError("nr02_completed_pass_required")
    for name, expected in ANCHORS.items():
        if summary["after_hashes"].get(name) != expected:
            raise ValueError("archive_anchor_mismatch:" + name)
    verify_hashes(archive, summary["after_hashes"])
    archive_protocol = read(archive / "protocol.json")
    helper_path = Path(__file__).with_name("nr_frozen_diagnosis.py")
    if digest(helper_path) != HELPER_SHA256:
        raise ValueError("private_category_helper_changed")
    bytecode_before = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        helper = importlib.import_module("scripts.phase4.nr_frozen_diagnosis")
    finally:
        sys.dont_write_bytecode = bytecode_before
    if Path(helper.__file__).resolve() != helper_path.resolve():
        raise ValueError("private_category_helper_origin_mismatch")
    groups = sorted(name for name in summary["groups"] if name.endswith("-primary") or name.endswith("-S2"))
    expected_groups = {
        f"{family}-{prevalence}-{stress}"
        for family in range(3)
        for prevalence in (0.01, 0.05)
        for stress in ("primary", "S2")
    }
    if set(groups) != expected_groups:
        raise ValueError("diagnostic_group_coverage_mismatch")
    output.mkdir(parents=True, exist_ok=True)
    all_lawful, all_fraud, comparisons = [], [], {}
    for name in groups:
        if time.monotonic() - started > 1800:
            raise ValueError("supplement_compute_budget_exceeded")
        group = summary["groups"][name]
        replay = group["reconstruction"]
        if not replay.get("array_parity") or set(replay["arrays_compared"]) != helper.ARRAY_KEYS:
            raise ValueError("prior_full_reconstruction_parity_required:" + name)
        data_path = inside(archive, "data/audit/" + name + ".npz")
        meta_path = data_path.with_suffix(".json")
        metadata = read(meta_path)
        if metadata["sha256"] != digest(data_path):
            raise ValueError("archived_sidecar_hash_mismatch:" + name)
        data = arrays(data_path)
        helper.validate_group(data, metadata, archive_protocol["current_features"])
        score_path = inside(nr02, group["scores"]["path"])
        score_key = str(score_path.relative_to(nr02)).replace("\\", "/")
        if manifest["files"].get(score_key) != group["scores"]["sha256"]:
            raise ValueError("group_score_binding_mismatch:" + name)
        score_archive = arrays(score_path)
        action = arrays(inside(archive, "predictions/" + name + ".npz"))["M3-0"]
        validate_alignment(data, score_archive, action)
        categories = helper.private_categories(metadata["seed"], metadata["stress"], data)
        tables = cohort_tables(data, score_archive["score"], action, categories, name)
        all_lawful.extend(tables["lawful"])
        all_fraud.extend(tables["fraud"])
        lawful = next(row for row in tables["lawful"] if row["cohort"] == "all_lawful" and row["phase"] == "all20")
        recorded = group["measured"]
        for actual, expected in (
            (lawful["eligible_rows"], recorded["lawful_instructions"]),
            (lawful["false_interventions"], recorded["fp"]),
            (lawful["eligible_owners"], recorded["active_lawful_owners"]),
            (lawful["affected_owners"], recorded["affected_lawful_owners"]),
        ):
            if actual != expected:
                raise ValueError("lawful_scalar_parity_mismatch:" + name)
        for row in tables["fraud"]:
            if row["cohort"] in replay["private_cohorts"]:
                previous = replay["private_cohorts"][row["cohort"]]
                if row["fraud_rows"] != previous["fraud_rows"] or row["detected"] != previous["detected_fraud_rows"]:
                    raise ValueError("private_cohort_parity_mismatch:" + name)
        fraud_by_name = {row["cohort"]: row for row in tables["fraud"]}
        for marginal in ("app_shift", "app_no_shift"):
            for field in ("fraud_rows", "detected", "missed", "eligible_rows", "ineligible_rows", "cases"):
                if (
                    fraud_by_name[marginal + "_urgent"][field] + fraud_by_name[marginal + "_regular"][field]
                    != fraud_by_name[marginal][field]
                ):
                    raise ValueError("app_urgency_crosscell_partition_mismatch:" + name)
        urgent_owners = sum(category["scenario"] == 0 and category["urgent"] for category in categories.values())
        if urgent_owners != metadata["lawful_urgent_owners"]:
            raise ValueError("lawful_urgent_owner_count_mismatch:" + name)
        comparisons[name] = dict(
            saved_counts_parity=True,
            saved_private_cohort_parity=True,
            previous_full_11_array_replay_parity=True,
            urgent_lawful_owners=urgent_owners,
        )
        print(
            json.dumps(dict(stage="saved_diagnostic_tables", group=name, inference_rows=0, replay_rows=0)), flush=True
        )
    verify_hashes(archive, summary["after_hashes"])
    verify_hashes(nr02, manifest["files"])
    if digest(nr02 / "manifest.json") != manifest_hash or digest(helper_path) != HELPER_SHA256:
        raise ValueError("input_changed_during_postprocessing")
    write(
        output / "tables.json",
        dict(
            status="complete_descriptive_coverage",
            fits=0,
            inference_rows=0,
            replay_rows=0,
            groups=12,
            elapsed_seconds=time.monotonic() - started,
            archive_hashes_unchanged=True,
            nr02_hashes_unchanged=True,
            nr02_manifest_sha256=manifest_hash,
            helper_sha256=HELPER_SHA256,
            postprocessor_sha256=digest(__file__),
            parity=comparisons,
            lawful=all_lawful,
            fraud=all_fraud,
            definitions=dict(
                lawful_owner_urgent="private scenario=lawful and urgent=True; truth-negative rows",
                lawful_owner_regular="private scenario=lawful and urgent=False; truth-negative rows",
                fraud_owner_lawful_rows="truth-negative rows of owners carrying an APP/ATO case; explicit complement",
                all_lawful="all truth-negative rows, including lawful rows of fraud-case owners",
                fp_denominator="eligible lawful instructions in this cohort and phase",
                affected_owner_denominator="owners with eligible lawful instructions in this cohort and phase",
                scores="eligible lawful rows only; fraud cohorts have all-fraud and eligible-fraud score summaries",
                app_crosscells="APP private shift/no_shift crossed with independently sampled urgent/regular; four disjoint truth-positive cells",
                target_j10_12="archived generation positions 10,11,12; offline phase diagnostic only",
            ),
            limitations=[
                "Descriptive completion of viewed synthetic audit; no new gates or inference.",
                "APP no_shift is a private assignment and may coexist with ordinary urgency.",
                "Private categories recovered only where prior full frozen replay passed.",
                "Lawful-owner cohorts omit fraud-owner lawful rows; the separate complement and all_lawful reconcile totals.",
            ],
        ),
    )
    for filename, rows in (("lawful-analogues.csv", all_lawful), ("app-categories.csv", all_fraud)):
        flattened = []
        for row in rows:
            flat = {key: value for key, value in row.items() if not isinstance(value, dict)}
            for key, value in row.items():
                if isinstance(value, dict):
                    flat.update({key + "_" + field: item for field, item in value.items()})
            flattened.append(flat)
        with (output / filename).open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(flattened[0]))
            writer.writeheader()
            writer.writerows(flattened)
    output_files = {path.name: digest(path) for path in sorted(output.iterdir()) if path.is_file()}
    write(
        output / "manifest.json",
        dict(
            files=output_files,
            nr02_manifest_sha256=manifest_hash,
            archive_hashes_unchanged=True,
            nr02_hashes_unchanged=True,
        ),
    )
    print(
        json.dumps(dict(status="complete_descriptive_coverage", groups=12, fits=0, inference_rows=0, replay_rows=0)),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--nr02", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        run(args.archive, args.nr02, args.output)
    except Exception as error:
        print(json.dumps(dict(status="stopped", error=type(error).__name__, detail=str(error))), flush=True)
        raise


if __name__ == "__main__":
    main()
