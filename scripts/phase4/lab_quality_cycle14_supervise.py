"""Serial resource-owned cycle14 execution; failures consume attempts, never retry."""

import argparse
import json
import sys
import time
from pathlib import Path

from safeflow.experiment import write_json
from scripts.phase4.issue9_supervisor import ResourceLimits, supervise_stage
from scripts.phase4.lab_quality_cycle5 import read_json
from scripts.phase4.lab_quality_cycle14 import verified

ROLES = {
    "observation_mixture_xgb": "candidate",
    "weighting_pilot_xgb": "pilot",
    "robust_weights_xgb": "candidate",
    "sequence_xgb": "candidate",
    "linear_logistic": "control",
    "linear_pauc": "candidate",
}
INNER_FITS = {name: 1 if name.startswith("linear_") else 2 for name in ROLES}


def validated_order(protocol):
    candidates, order = protocol.get("candidates"), protocol.get("candidate_order")
    if not isinstance(candidates, dict) or set(candidates) != set(ROLES):
        raise ValueError("cycle14 requires the exact six registered candidate names")
    if any(
        not isinstance(candidates[name], dict) or candidates[name].get("role") != role for name, role in ROLES.items()
    ):
        raise ValueError("cycle14 candidate, pilot or control role changed")
    if (
        not isinstance(order, list)
        or len(order) != 6
        or any(type(name) is not str for name in order)
        or set(order) != set(ROLES)
    ):
        raise ValueError("cycle14 candidate_order must list each registered name exactly once")
    if order.index("weighting_pilot_xgb") >= order.index("robust_weights_xgb"):
        raise ValueError("cycle14 weighting pilot must precede robust weighting")
    if any(
        type(protocol.get(field)) is not int or protocol[field] != expected
        for field, expected in (("maximum_outer_fit_attempts", 6), ("maximum_inner_classifier_fits", 10))
    ):
        raise ValueError("cycle14 registered budget must be six outer and ten inner fits")
    return tuple(order)


def reserve_fit_attempt(output, name, protocol):
    """Persist conservative attempt consumption before launching the worker.

    A failed launch remains consumed; dependency skips do not consume a fit.
    This single-writer ledger is separate from candidate directories because
    fit_one intentionally refuses an already existing candidate directory.
    """
    validated_order(protocol)
    target = Path(output) / "fit-attempts.json"
    ledger = read_json(target) if target.exists() else {"attempts": []}
    attempts = ledger["attempts"]
    names = [row["candidate_id"] for row in attempts]
    if (
        len(names) != len(set(names))
        or any(candidate not in ROLES for candidate in names)
        or any(row["inner_classifier_limit"] != INNER_FITS[row["candidate_id"]] for row in attempts)
    ):
        raise ValueError("cycle14 attempt ledger changed or contains invalid candidates")
    if name not in ROLES or name in names:
        raise ValueError("cycle14 fit is unregistered or already consumed")
    if (
        len(attempts) + 1 > protocol["maximum_outer_fit_attempts"]
        or sum(row["inner_classifier_limit"] for row in attempts) + INNER_FITS[name]
        > protocol["maximum_inner_classifier_fits"]
    ):
        raise ValueError("cycle14 fit budget exhausted before launch")
    attempts.append({"candidate_id": name, "inner_classifier_limit": INNER_FITS[name], "reserved_before_launch": True})
    write_json(target, ledger)
    return ledger


def run_all(output):
    output = Path(output).resolve()
    _, protocol = verified(output)
    order = validated_order(protocol)
    marker = output / "supervision-registration.json"
    if (
        marker.exists()
        or (output / "candidates").exists()
        or (output / "A").exists()
        or (output / "C").exists()
        or (output / "fit-attempts.json").exists()
    ):
        raise ValueError("cycle14 supervisor requires an untouched registration")
    limits = ResourceLimits.from_protocol(protocol["resources"])
    if limits.per_fit_wall_seconds > 300 or limits.sampled_total_rss_bytes > 5 * 1024**3:
        raise ValueError("cycle14 resources exceed 300 seconds per fit or 5 GiB sampled RSS")
    write_json(marker, {"protocol": protocol, "started_at_epoch": time.time(), "no_retries": True})
    started = time.monotonic()
    reports = []

    def stage(name, module, arguments, *, is_fit=False):
        if is_fit:
            reserve_fit_attempt(output, arguments[-1], protocol)
        report = supervise_stage(
            output,
            [sys.executable, "-m", module, *arguments],
            limits=limits,
            stage=name,
            total_started=started,
            is_fit=is_fit,
        )
        reports.append(report)
        states = [read_json(p) for p in (output / "candidates").glob("*/state.json")]
        attempts = (
            read_json(output / "fit-attempts.json")["attempts"] if (output / "fit-attempts.json").exists() else []
        )
        fits = len(attempts)
        inners = sum(row["inner_classifier_limit"] for row in attempts)
        observed_fits = sum(bool(s.get("fit_attempted")) for s in states)
        observed_inners = sum(s.get("inner_classifier_limit", 0) for s in states if s.get("fit_attempted"))
        if observed_fits > fits or observed_inners > inners:
            raise ValueError("worker fit state exceeds reserved attempts")
        if fits > 6 or inners > 10:
            raise ValueError("registered fit budget exceeded")
        write_json(
            output / "supervision-summary.json",
            {
                "status": "running",
                "reports": reports,
                "fit_attempts_consumed": fits,
                "inner_classifier_attempt_upper_bound": inners,
                "worker_reported_fit_attempts": observed_fits,
                "attempt_counting": "launch reservations include failed launches; skipped dependencies excluded",
                "elapsed_seconds": time.monotonic() - started,
            },
        )
        print(json.dumps({"stage": name, "status": report["status"], "reason": report.get("reason")}), flush=True)
        return report["status"] == "succeeded"

    preparation = [(f"prepare-A-{w}", ["--prepare-a", str(output), w]) for w in protocol["training_worlds"]]
    preparation += [("prepare-C", ["--prepare-c", str(output)]), ("freeze-preparation", ["--freeze", str(output)])]
    for name, args in preparation:
        if not stage(name, "scripts.phase4.lab_quality_cycle14", args):
            raise RuntimeError(f"mandatory preparation incomplete: {name}")
    if not stage("freeze-fit", "scripts.phase4.lab_quality_cycle14_fit", ["--freeze", str(output)]):
        raise RuntimeError("fit registration incomplete")
    for name in order:
        directory = output / "candidates" / name
        if name == "robust_weights_xgb":
            pilot = output / "candidates/weighting_pilot_xgb"
            if not (pilot / "fresh-reload.json").exists() or read_json(pilot / "state.json")["status"] != "complete":
                directory.mkdir(parents=True, exist_ok=True)
                write_json(
                    directory / "state.json",
                    {
                        "status": "not_run_dependency",
                        "fit_attempted": False,
                        "reason": "pilot was not freshly verified",
                    },
                )
                continue
        ok = stage("fit-" + name, "scripts.phase4.lab_quality_cycle14_fit", ["--fit", str(output), name], is_fit=True)
        if ok:
            ok = stage("reload-" + name, "scripts.phase4.lab_quality_cycle14_fit", ["--reload", str(output), name])
        if not ok:
            state = (
                read_json(directory / "state.json") if (directory / "state.json").exists() else {"fit_attempted": False}
            )
            state.update(
                status="implementation_failed" if reports[-1].get("limit_exceeded") is None else "resource_incomplete",
                failed_stage=reports[-1]["stage"],
                reason=reports[-1].get("reason"),
            )
            directory.mkdir(parents=True, exist_ok=True)
            write_json(directory / "state.json", state)
    if not stage("selection", "scripts.phase4.lab_quality_cycle14_fit", ["--select", str(output)]):
        raise RuntimeError("selection verification failed")
    selection = read_json(output / "selection.json")
    if not stage("sensitivity", "scripts.phase4.lab_quality_cycle14_fit", ["--sensitivity", str(output)]):
        summary = read_json(output / "supervision-summary.json")
        summary.update(status="sensitivity_incomplete", all_resources_succeeded=False)
        write_json(output / "supervision-summary.json", summary)
        raise RuntimeError("sensitivity verification failed")
    summary = read_json(output / "supervision-summary.json")
    summary.update(
        status="completed_development",
        all_resources_succeeded=all(r["status"] == "succeeded" for r in reports),
        elapsed_seconds=time.monotonic() - started,
    )
    write_json(output / "supervision-summary.json", summary)
    return selection


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-all", type=Path, required=True)
    print(json.dumps(run_all(parser.parse_args().run_all)))
