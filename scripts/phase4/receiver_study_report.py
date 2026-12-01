"""Complete source measurements; conditional frontier is not detector quality."""

import argparse
import math
import platform
from collections import Counter
from itertools import product
from pathlib import Path

import numpy as np

from scripts.phase4.event_v2_run import digest, read_json, save_json
from scripts.phase4.receiver_observation_v1 import FEATURE_NAMES, WINDOWS


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def describe_sources(features, index):
    if (
        features.dtype != np.dtype("int64")
        or features.ndim != 5
        or features.shape[-1] != len(FEATURE_NAMES)
        or (features < -1).any()
        or index["feature_names"] != list(FEATURE_NAMES)
    ):
        raise ValueError("invalid_source_matrix")
    roots, regimes = index["roots"], index["regime_names"]
    if (
        len(roots) != features.shape[0]
        or len(regimes) != features.shape[1]
        or len(set(roots)) != len(roots)
        or len(set(regimes)) != len(regimes)
        or not features.shape[2]
        or not features.shape[3]
    ):
        raise ValueError("unpaired_source_index")
    try:
        ideal, local = regimes.index("shared_full"), regimes.index("local")
    except ValueError as exc:
        raise ValueError("canonical_and_local_references_required") from exc
    names = {name: i for i, name in enumerate(FEATURE_NAMES)}

    def column(rows, name):
        return rows[..., names[name]]

    def describe(rows, canonical):
        count = int(np.prod(rows.shape[:-1]))
        result = dict(
            probes=count,
            source_available_probes=int(column(rows, "source_available").sum()),
            onward_available_probes=int(column(rows, "onward_available").sum()),
            windows={},
        )
        for window, _delta in WINDOWS:
            result["windows"][window] = {}
            for direction in ("incoming", "outgoing"):
                prefix = f"{direction}_"
                observed = column(rows, prefix + "observed_count_" + window)
                amount = column(rows, prefix + "observed_minor_" + window)
                distinct = column(rows, prefix + "distinct_counterparties_lower_bound_" + window)
                total = column(rows, prefix + "total_count_" + window)
                complete = column(rows, prefix + "complete_" + window)
                canonical_count = column(canonical, prefix + "total_count_" + window)
                canonical_amount = column(canonical, prefix + "total_minor_" + window)
                canonical_distinct = column(canonical, prefix + "total_distinct_counterparties_" + window)
                credited = np.maximum(observed, 0)
                credited_minor = np.maximum(amount, 0)
                credited_distinct = np.maximum(distinct, 0)
                if (canonical_count < 0).any() or (canonical_amount < 0).any() or (canonical_distinct < 0).any():
                    raise ValueError("canonical_reference_not_complete")
                if (
                    (credited > canonical_count).any()
                    or (credited_minor > canonical_amount).any()
                    or (credited_distinct > canonical_distinct).any()
                ):
                    raise ValueError("delivered_exceeds_canonical_reference")
                if (
                    (complete < 0).any()
                    or (complete > 1).any()
                    or (total[complete == 1] != observed[complete == 1]).any()
                    or (total[complete == 0] != -1).any()
                ):
                    raise ValueError("invalid_completeness_and_unknown")
                delivered_count, full_count = int(credited.sum()), int(canonical_count.sum())
                delivered_minor, full_minor = int(credited_minor.sum()), int(canonical_amount.sum())
                delivered_distinct, full_distinct = int(credited_distinct.sum()), int(canonical_distinct.sum())
                result["windows"][window][direction] = dict(
                    complete_probes=int(complete.sum()),
                    unknown_observed_probes=int((observed == -1).sum()),
                    unknown_total_probes=int((total == -1).sum()),
                    known_zero_total_probes=int((total == 0).sum()),
                    known_positive_total_probes=int((total > 0).sum()),
                    partial_observed_probes=int(((observed >= 0) & (complete == 0)).sum()),
                    partial_zero_observed_probes=int(((observed == 0) & (complete == 0)).sum()),
                    delivered_count=delivered_count,
                    canonical_count=full_count,
                    omitted_count=full_count - delivered_count,
                    count_recovery=_ratio(delivered_count, full_count),
                    delivered_minor=delivered_minor,
                    canonical_minor=full_minor,
                    amount_recovery=_ratio(delivered_minor, full_minor),
                    distinct_lower_bound_sum=delivered_distinct,
                    canonical_distinct_sum=full_distinct,
                    distinct_recovery=_ratio(delivered_distinct, full_distinct),
                    unresolved_receiver_sum=int(
                        np.maximum(column(rows, "unresolved_receiver_count_" + window), 0).sum()
                    ),
                    unresolved_sender_sum=int(np.maximum(column(rows, "unresolved_sender_count_" + window), 0).sum()),
                )
        return result

    groups, paired = [], []
    for root_index, root in enumerate(roots):
        baseline = features[root_index, ideal]
        for regime_index, regime in enumerate(regimes):
            rows = features[root_index, regime_index]
            groups.append(
                dict(
                    root=root, regime=regime, first=describe(rows[:, :1], baseline[:, :1]), all=describe(rows, baseline)
                )
            )
        increments = {}
        for label, positions in (("first", slice(0, 1)), ("all", slice(None))):
            increments[label] = {}
            for window, _delta in WINDOWS:
                for direction in ("incoming", "outgoing"):
                    name = f"{direction}_observed_count_{window}"
                    a = np.maximum(column(features[root_index, ideal, :, positions], name), 0)
                    b = np.maximum(column(features[root_index, local, :, positions], name), 0)
                    increments[label][f"{direction}_count_{window}"] = int(a.sum() - b.sum())
        paired.append(dict(root=root, **increments))
    return dict(
        groups=groups,
        paired_increments=paired,
        shared_information_recovered=any(row["first"]["incoming_count_1h"] > 0 for row in paired),
        absent_delivery_credited_zero_is_not_known_zero=True,
        independent_components=len(roots) * features.shape[2],
        canonical_probes=len(roots) * features.shape[2] * features.shape[3],
    )


def frontier_summary(frontier, protocol=None):
    if frontier.get("status") != "passed" or not isinstance(frontier.get("cells"), list):
        raise ValueError("terminal_frontier_required")
    allowed = {"ruled_out", "not_ruled_out", "unresolved"}
    statuses = [cell["status"] for cell in frontier["cells"]]
    if any(status not in allowed for status in statuses):
        raise ValueError("invalid_frontier_status")
    if protocol is not None:
        keys = ("regime", "app_fraction", "ato_fraction", "lawful_fraction", "owner_exposure")
        settings = protocol["frontier"]
        expected = set(
            product(
                [row["name"] for row in protocol["regimes"]],
                settings["app_fractions"],
                settings["ato_fractions"],
                settings["lawful_fractions"],
                settings["owner_exposures"],
            )
        )
        try:
            identities = [tuple(cell[key] for key in keys) for cell in frontier["cells"]]
            valid = len(set(identities)) == len(identities) and set(identities) == expected
            valid = valid and all(cell["prevalences"] == settings["prevalences"] for cell in frontier["cells"])
        except (KeyError, TypeError) as exc:
            raise ValueError("invalid_frontier_grid_identity") from exc
        if not valid:
            raise ValueError("complete_unique_frontier_grid_required")
    counts = Counter(statuses)
    return dict(
        cells=len(statuses),
        counts={key: counts[key] for key in sorted(allowed)},
        information="57 first-probe features only; hypothetical finite mixtures and mathematical owner exposure",
        model_quality_achieved=False,
        real_bank_feasibility_certified=False,
        unresolved_retained=True,
        prevalence_conditional_gates_invariant=True,
    )


def report_stage(output, protocol):
    output = Path(output)
    target = output / "report"
    target.mkdir(exist_ok=True)
    index = read_json(output / "sources" / "source_index.json")
    with np.load(output / "sources" / "features.npz", allow_pickle=False) as saved:
        features = saved["features"]
        source = describe_sources(features, index)
        representation_counts = {
            name: int(np.unique(features[:, m].reshape(-1, len(FEATURE_NAMES)), axis=0).shape[0])
            for m, name in enumerate(index["regime_names"])
        }
    controls = read_json(output / "controls" / "summary.json")
    if controls.get("status") != "passed":
        raise ValueError("valid_controls_required")
    frontier = read_json(output / "frontier" / "result.json")
    frontier_totals = frontier_summary(frontier, protocol)
    expected_cells = len(protocol["regimes"])
    for key in ("app_fractions", "ato_fractions", "lawful_fractions", "owner_exposures"):
        expected_cells *= len(protocol["frontier"][key])
    if frontier_totals["cells"] != expected_cells:
        raise ValueError("complete_frontier_grid_required")
    availability = read_json(output / "sources" / "availability_counts.json")
    attach_availability(source, availability)
    witnesses = read_json(output / "sources" / "prefix_witnesses.json")
    if (
        witnesses["features_sha256"] != digest(output / "sources" / "features.npz")
        or witnesses["prefix_hashes_sha256"] != digest(output / "sources" / "prefix_hashes.npz")
        or witnesses["canonical_probes"] != source["canonical_probes"]
    ):
        raise ValueError("counterfactual_reference_mismatch")
    with np.load(output / "sources" / "prefix_hashes.npz", allow_pickle=False) as saved:
        hashes = saved["hashes"]
        if (
            hashes.shape != tuple(index["shape"][:-1])
            or hashes.dtype.kind != "U"
            or not (np.char.str_len(hashes) == 64).all()
        ):
            raise ValueError("invalid_public_prefix_witnesses")
        prefix_counts = {name: int(np.unique(hashes[:, m]).size) for m, name in enumerate(index["regime_names"])}
    inputs = [
        output / "sources" / name
        for name in (
            "features.npz",
            "public-worlds.json",
            "source_index.json",
            "prefix_witnesses.json",
            "prefix_hashes.npz",
            "availability_counts.json",
        )
    ]
    inputs += [output / "controls" / "summary.json", output / "frontier" / "result.json"]
    resources = {stage: read_json(output / f"resources-{stage}.json") for stage in protocol["stages"][:-1]}
    result = dict(
        version="receiver-source-result.v1",
        date=protocol["authored_date"],
        status="passed",
        fit_attempts=0,
        source=source,
        availability_count_unit=availability["unit"],
        controls=controls,
        frontier=frontier_totals,
        counterfactual_witnesses=witnesses,
        unique_full_prefixes=prefix_counts,
        unique_representations=representation_counts,
        additional_representation_collisions={
            name: prefix_counts[name] - representation_counts[name] for name in index["regime_names"]
        },
        inputs={path.relative_to(output).as_posix(): digest(path) for path in inputs},
        prior_stage_resources=resources,
        final_allowed=False,
        activation_allowed=False,
        limits=[
            "Synthetic source operators, no genuine feed or bank dataset",
            "Counterfactual outcomes share public prefixes by construction; no extra independent samples",
            "Finite-template frontier is only first57 representation, not payer+receiver or arbitrary algorithm",
            "Mixture weights and mathematical owner exposure are assumptions, not measured fraud or 30-day quality",
            "Verification counts as lawful FP; h=0 is a favorable relaxation, not prevented-money evidence",
            "Solver limits retain unresolved cells; no model was trained or qualified",
        ],
        next_step="Review source recovery and conditional assumptions before a separate training protocol; final remains closed",
    )
    save_json(target / "result.json", result)
    text = [
        "# NR05-S1: общий отчёт",
        "",
        f"Дата: {protocol['authored_date']}.",
        "",
        "Синтетическая проверка источника завершена. Fit=0; рабочая модель и банковская эффективность не подтверждены.",
        "",
        f"Независимых account components: {source['independent_components']}; canonical probes: {source['canonical_probes']}.",
        f"Условных unique frontier cells: {frontier_totals['cells']}; статусы: {frontier_totals['counts']}.",
        "",
        "Полные root/regime measurements, controls, exact frontier witnesses и ресурсные данные сохранены рядом.",
        "Unknown отделён от полного нуля; credited absence означает отсутствие полученных записей, а не пустой банковский счёт.",
        "",
        "Граница относится к 57 first-probe features, заданным смесям и математическому owner exposure.",
        "not_ruled_out не является сертификатом рабочей политики; unresolved ячейки сохранены.",
        "Дальнейшее обучение требует отдельного протокола. Final, activation и deployment закрыты.",
        "",
    ]
    (target / "REPORT.md").write_text("\n".join(text), encoding="utf-8", newline="\n")
    return dict(
        status="passed",
        source_information_recovered=source["shared_information_recovered"],
        frontier=frontier_totals,
        model_quality_achieved=False,
    )


def attach_availability(source, availability):
    """Attach saved first-availability causes without inferring unmeasured causes."""
    expected_groups = [(row["root"], row["regime"]) for row in source["groups"]]
    if (
        availability.get("schema") != "receiver-first-availability-counts.v1"
        or [(row["root"], row["regime"]) for row in availability["groups"]] != expected_groups
    ):
        raise ValueError("paired_availability_groups_required")
    for measured, causes in zip(source["groups"], availability["groups"], strict=True):
        for label in ("first", "all"):
            for window, _ in WINDOWS:
                for direction in ("incoming", "outgoing"):
                    values = causes[label][window][direction]
                    if (
                        set(values) != {"late_arrival_count", "stale_snapshot_count", "late_source_count"}
                        or any(type(value) is not int or value < 0 for value in values.values())
                        or sum(values.values()) > measured[label]["windows"][window][direction]["omitted_count"]
                    ):
                        raise ValueError("availability_exceeds_omitted_records")
                    measured[label]["windows"][window][direction].update(values)


def verify_closed_catalog(output):
    """Verify the full frozen inventory before consuming any saved rows."""
    output = Path(output).resolve(strict=True)
    closure = read_json(output / "CATALOG_CLOSURE.json")
    expected = closure["files"]
    actual = {path.relative_to(output).as_posix() for path in output.rglob("*") if path.is_file()}
    if actual != set(expected) | {"CATALOG_CLOSURE.json"}:
        raise ValueError("closed_catalog_file_set_mismatch")
    for name, record in expected.items():
        path = (output / name).resolve(strict=True)
        if (
            not path.is_relative_to(output)
            or path.stat().st_size != record["bytes"]
            or digest(path) != record["sha256"]
        ):
            raise ValueError("closed_catalog_payload_mismatch")
    return closure


def negative_source_summary(output):
    """Posthoc deterministic reduction; never resumes the registered pipeline."""
    output = Path(output)
    if (output / "frontier").exists() or (output / "report").exists():
        raise ValueError("downstream_not_run_required")
    closure = verify_closed_catalog(output)
    if closure.get("state") != "controls_failed_frontier_not_started" or any(
        closure.get(name) != 0 for name in ("fit_attempts", "frontier_attempts", "report_stage_attempts")
    ):
        raise ValueError("closed_negative_zero_fit_required")
    controls = read_json(output / "controls/summary.json")
    if controls.get("status") != "failed" or controls.get("passed") is not False:
        raise ValueError("failed_controls_required")
    for name, expected in controls["input_sha256"].items():
        path = (output / name).resolve(strict=True)
        if not path.is_relative_to(output.resolve()) or digest(path) != expected:
            raise ValueError("control_source_hash_mismatch")
    index = read_json(output / "sources/source_index.json")
    with np.load(output / "sources/features.npz", allow_pickle=False) as saved:
        source = describe_sources(saved["features"], index)
    availability = read_json(output / "sources/availability_counts.json")
    attach_availability(source, availability)
    return dict(
        version="receiver-source-negative-result.v1",
        status="blocked_negative_control",
        result_kind="posthoc_reduction_of_closed_saved_data",
        fit_attempts=0,
        controls=controls,
        source=source,
        availability_count_unit=availability["unit"],
        frontier=dict(status="not_run", reason="registered_controls_failed"),
        registered_report=dict(status="not_run"),
        model_quality_achieved=False,
        real_bank_feasibility_certified=False,
        final_allowed=False,
        activation_allowed=False,
        deployment_allowed=False,
        inputs={
            name: value["sha256"]
            for name, value in closure["files"].items()
            if name.startswith(("sources/", "controls/"))
        },
        closure_sha256=digest(output / "CATALOG_CLOSURE.json"),
        closed_inventory=dict(
            files=len(closure["files"]), bytes=sum(row["bytes"] for row in closure["files"].values())
        ),
    )


def aggregate_sources(source):
    """Pool paired record exposures, not independent samples or root percentages."""
    regimes = list(dict.fromkeys(row["regime"] for row in source["groups"]))
    result = []
    for regime in regimes:
        rows = [row for row in source["groups"] if row["regime"] == regime]
        combined = dict(regime=regime)
        for label in ("first", "all"):
            combined[label] = dict(probes=sum(row[label]["probes"] for row in rows), windows={})
            for window, _ in WINDOWS:
                combined[label]["windows"][window] = {}
                for direction in ("incoming", "outgoing"):
                    values = [row[label]["windows"][window][direction] for row in rows]
                    totals = {key: sum(row[key] for row in values) for key in values[0] if not key.endswith("recovery")}
                    for ratio, numerator, denominator in (
                        ("count_recovery", "delivered_count", "canonical_count"),
                        ("amount_recovery", "delivered_minor", "canonical_minor"),
                        ("distinct_recovery", "distinct_lower_bound_sum", "canonical_distinct_sum"),
                    ):
                        totals[ratio] = _ratio(totals[numerator], totals[denominator])
                    combined[label]["windows"][window][direction] = totals
        result.append(combined)
    return result


def write_negative_closeout(output, destination, review_evidence):
    """Write a fresh closeout outside the frozen scientific catalog."""
    output, destination = Path(output).resolve(strict=True), Path(destination).resolve()
    if destination == output or destination.is_relative_to(output) or output.is_relative_to(destination):
        raise ValueError("closeout_must_be_separate_from_frozen_catalog")
    if destination.exists():
        raise ValueError("fresh_closeout_destination_required")
    result = negative_source_summary(output)
    review_evidence = Path(review_evidence).resolve(strict=True)
    review = read_json(review_evidence)
    review_inputs = {
        "features.npz": "sources/features.npz",
        "source_index.json": "sources/source_index.json",
        "panels.npz": "controls/panels.npz",
        "summary.json": "controls/summary.json",
    }
    if review["inputs_unchanged"] is not True or review["input_sha256_before"] != review["input_sha256_after"]:
        raise ValueError("independent_review_changed_inputs")
    if any(review["input_sha256_before"][name] != result["inputs"][target] for name, target in review_inputs.items()):
        raise ValueError("independent_review_input_mismatch")
    if any(
        not row["p_matches_registered"] or row["p_recomputed"] != result["controls"]["panels"][name]["p"]
        for name, row in review["panels"].items()
    ):
        raise ValueError("independent_review_p_mismatch")
    review_summary = dict(
        sha256=digest(review_evidence),
        method=review["method"],
        inputs_unchanged=review["inputs_unchanged"],
        recomputed_archive_sha256=review["recomputed_archive_sha256"],
        panels={
            name: {
                key: row[key]
                for key in (
                    "p_recomputed",
                    "p_matches_registered",
                    "active_columns_rebuilt_equal",
                    "max_absolute_statistic_difference_from_saved",
                    "exact_winner_numerator",
                    "exact_winner_variance",
                    "exact_winner_t_squared",
                )
            }
            for name, row in review["panels"].items()
        },
    )
    closure = read_json(output / "CATALOG_CLOSURE.json")
    registration = read_json(output / "registration.json")
    protocol = read_json(output / "protocol.json")
    attempts = read_json(output / "attempts.json")
    if [row["stage"] for row in attempts] != ["development", "sources", "controls"] or not math.isclose(
        sum(row["elapsed_seconds"] for row in attempts), closure["scientific_elapsed_seconds"], rel_tol=1e-12
    ):
        raise ValueError("negative_attempt_lineage_mismatch")
    if (
        digest(output / "registration.json") != closure["registration_sha256"]
        or digest(output / "attempts.json") != closure["checkpoint_sha256"]
    ):
        raise ValueError("closure_registration_checkpoint_mismatch")
    witnesses = read_json(output / "sources/prefix_witnesses.json")
    if witnesses["canonical_probes"] != result["source"]["canonical_probes"] or any(
        witnesses[key] != digest(output / "sources" / name)
        for key, name in (("features_sha256", "features.npz"), ("prefix_hashes_sha256", "prefix_hashes.npz"))
    ):
        raise ValueError("counterfactual_reference_mismatch")
    result.update(
        date=closure["date"],
        independent_saved_assignment_review=review_summary,
        source_inventory={
            key: read_json(output / "sources/summary.json")[key]
            for key in ("matrix_shape", "canonical_probes", "projected_prefixes", "canonical_settlements")
        },
        protocol_sha256=digest(output / "protocol.json"),
        source_commit=registration["source_commit"],
        source_code_sha256=registration["sources"],
        registered_runtime_versions=registration["runtime_versions"],
        reducer=dict(source_sha256=digest(Path(__file__)), python=platform.python_version(), numpy=np.__version__),
        checkpoint_sha256=closure["checkpoint_sha256"],
        registration_sha256=closure["registration_sha256"],
        producer=read_json(output / "adoption.json"),
        development=read_json(output / "development/checks.json"),
        counterfactual_witnesses=witnesses,
        aggregate_source=aggregate_sources(result["source"]),
        source_regimes=protocol["regimes"],
        scientific_attempts=[
            {key: row[key] for key in ("stage", "status", "elapsed_seconds", "registration_sha256", "reason")}
            | {"inherited": "original_attempt" in row, "producer_registration_sha256": row.get("producer_sha256")}
            for row in attempts
        ],
        resources={
            stage: read_json(output / f"resources-{stage}.json") for stage in ("development", "sources", "controls")
        },
        scientific_elapsed_seconds=closure["scientific_elapsed_seconds"],
        resource_limits=protocol["resources"],
        next_step="Separate E00 source-target/as-of evidence audit, fit=0; no NR05 gate retry",
        limitations=[
            "Synthetic ledger/operators and sensitivity regimes; no real feed, measured market frequencies or fraud association",
            "576 underlying account components; probes, 14 projections and lawful/APP/ATO twins are paired, not new independent cases",
            "First=one candidate per component; all=20 candidates per component; overlapping windows sum record/assessment exposures",
            "Missing delivery credited zero for recovery is distinct from observed partial zero and known complete zero",
            "31d history and 20 probes do not measure 30-day burden; no coverage minima, prevalence estimate or frontier computed",
            "Failed null_position remains failed; reproduced saved statistics allow a rare rejection explanation, not proof of its sole cause",
            "No learned policy, training, threshold selection, final, activation or deployment",
        ],
    )
    # Keep machine-local source/output locations only in the private receipt.
    result["producer"] = {
        key: result["producer"][key]
        for key in (
            "producer_sha256",
            "producer_checkpoint_sha256",
            "producer_closure_sha256",
            "producer_source_commit",
            "stages",
            "elapsed_seconds",
            "algorithm_sources",
            "runtime_versions",
        )
    }
    destination.mkdir(parents=True)
    save_json(destination / "NR05_SOURCE_STUDY_RESULT.json", result)
    lines = [
        "# NR05-S1: отрицательный результат проверки источника",
        "",
        f"Дата: {result['date']}.",
        "",
        "Пакет остановлен на зарегистрированном negative-control gate. `null_position`: p=0,001 при alpha=0,01; failed.",
        "Development и sources завершены, controls сохранены; frontier и registered report не запускались. Fit=0.",
        "Этот отчёт - posthoc reduction закрытого каталога, а не выполненный зарегистрированный report stage.",
        "",
        "## Данные и измерения",
        "",
        "Три roots, 576 underlying account components, 11520 canonical probes, 161280 проекций в 14 regimes, 24480 canonical settlements и 57 features.",
        "Probes, проекции, перекрывающиеся окна и lawful/APP/ATO counterfactual twins парные; их нельзя считать дополнительными независимыми случаями.",
        "First означает один candidate на component (576), all - двадцать (11520). Все root/regime/window/direction и численные support counts сохранены в JSON.",
        "Recovery = сумма полученных records / сумма canonical records на тех же probes; это record/assessment exposures, а не доля fraud и не банковское качество.",
        "",
        "| Regime | Incoming first 1h: delivered/canonical | Recovery | Complete / known zero / partial / unknown observed |",
        "|---|---:|---:|---:|",
    ]
    for row in result["aggregate_source"]:
        values = row["first"]["windows"]["1h"]["incoming"]
        ratio = values["count_recovery"]
        percentage = "не определено" if ratio is None else f"{100 * ratio:.2f}%"
        lines.append(
            f"| {row['regime']} | {values['delivered_count']}/{values['canonical_count']} | {percentage} | "
            f"{values['complete_probes']} / {values['known_zero_total_probes']} / "
            f"{values['partial_observed_probes']} / {values['unknown_observed_probes']} |"
        )
    lines += [
        "",
        "Known zero является подмножеством complete; partial включает observed zero. Unknown observed отделён от unknown total.",
        "Denominator 1296 в incoming first 1h - сумма records на 576 first probes: 288 probes имеют count=0, 144 - count=1, 144 - count=8. Это не 1296 probes, scalar cells или fraud cases.",
        "Unknown delivery засчитывается как ноль только в числителе recovery; это не установленная пустая история.",
        "Paired shared_full-local increments по каждому root, first/all и окну сохранены отдельно. Корректность source recovery не доказывает fraud association.",
        "",
        "![Recovery](figures/NR05_SOURCE_STUDY_RECOVERY.png)",
        "",
        "График показывает first/all incoming/outgoing pooled ratios по трём окнам; панели имеют разные denominators.",
        "",
        "![First availability](figures/NR05_SOURCE_STUDY_AVAILABILITY.png)",
        "",
        "График использует all probes, окно 24h. Late arrival, stale snapshot и late source - сохранённые причины; scope, loss, retention и unknown могут давать дополнительные пропуски.",
        "",
        "## Controls и остановка",
        "",
        "| Panel | Observed maximum | p | Gate |",
        "|---|---:|---:|---|",
    ]
    for name, panel in result["controls"]["panels"].items():
        lines.append(
            f"| {name} | {panel['observed']:.9f} | {panel['p']:.3f} | {'passed' if panel['passed'] else 'failed'} |"
        )
    lines += [
        "",
        "![Controls](figures/NR05_SOURCE_STUDY_CONTROLS.png)",
        "",
        "Для каждого panel сохранены исходные 999 draws. Графики переиспользуют saved arrays; новых randomizations нет.",
        "Diagnostic labels не являются fraud truth. Два positive controls passed не отменяют failed negative control; union bound для двух null panels - 0,02.",
        "Ограниченный независимый read-only пересчёт saved null assignments воспроизвёл p-values; max statistic difference 3,54e-14.",
        "Точный winning numerator=-388, variance=5952, T²=9409/372 восстановлен отдельно. В проверенной части вычислительная ошибка не установлена.",
        "Редкое случайное null rejection совместимо с результатом, но не доказано единственной причиной. Fraud leakage или её отсутствие во всех путях не установлены.",
        "`incomplete/worker_exit_1` - ожидаемое сохранение failed scientific gate, не подтверждение ошибки monitor или памяти. Frontier grid отсутствует; его значения и coverage minima не оценивались.",
        "",
        "## Ресурсы и происхождение",
        "",
        f"Три scientific attempts с inherited R1: {result['scientific_elapsed_seconds']:.12f} s; fit=0.",
        "",
        "| Stage | Attempt wall s | Sampled total RSS bytes | Supervisor |",
        "|---|---:|---:|---|",
    ]
    for attempt in result["scientific_attempts"]:
        resource = result["resources"][attempt["stage"]]
        lines.append(
            f"| {attempt['stage']} | {attempt['elapsed_seconds']:.12f} | {resource['peak_rss_bytes']} | {resource['status']} |"
        )
    lines += [
        "",
        "Resources использованы отдельно от attempt wall: время supervisor внутри attempt меньше и не подменяет бюджет attempts.",
        "Windows Job commit 6 GiB, RSS cap 5 GiB, четыре CPUs, одна numerical thread, sampling 0,25 s. В сохранённых receipts нет limit_exceeded, monitor_error или оставшихся descendants.",
        f"R2 closure SHA-256: `{result['closure_sha256']}`.",
        f"Checkpoint SHA-256: `{result['checkpoint_sha256']}`.",
        f"Private registration SHA-256: `{result['registration_sha256']}`.",
        f"Сверен полный catalog: {result['closed_inventory']['files']} files, {result['closed_inventory']['bytes']} bytes до closure.",
        "Inputs, source hashes, registered runtime, producer R1 lineage, reducer hash/runtime, все attempts и resources включены в JSON; точные локальные пути находятся только в private receipt.",
        "Historical source snapshots, закрытые R1/R2 и исходные controls сохранены без изменения.",
        "",
        "## Границы и следующий шаг",
        "",
        "Измерены свойства синтетического transport/source, а не доступ настоящего feed и не качество модели. 31 день lookback и 20 probes не измеряют 30-дневное неудобство.",
        "Не получены working model, FPR/recall/burden, денежный эффект, оценка prevalence или minimum coverage. Final, activation и deployment закрыты.",
        "Следующий отдельный пакет - E00, fit=0: точная source-target/as-of привязка, содержимое и условия использования доступного источника. Изменение NR05 gate или повторный controls run не входят в этот closeout.",
        "",
    ]
    (destination / "NR05_SOURCE_STUDY_RESULT.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    save_json(
        destination / "PRIVATE_RECEIPT.json",
        dict(
            input=str(output),
            output=str(destination),
            review_evidence=str(review_evidence),
            closure_sha256=result["closure_sha256"],
        ),
    )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Reduce a closed failed zero-fit study without resuming it")
    parser.add_argument("--closed-output", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--review-evidence", type=Path, required=True)
    options = parser.parse_args()
    write_negative_closeout(options.closed_output, options.destination, options.review_evidence)
