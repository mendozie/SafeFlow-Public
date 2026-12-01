"""Descriptive postprocessing only; never changes frozen selection or gates."""

import json
from datetime import datetime
from pathlib import Path

import numpy as np


def case_latency_summary(data, action, timestamps):
    """Evaluation-only case grouping; detection is the policy action timestamp."""
    stamps = np.asarray(timestamps, dtype=np.float64)
    cases = np.unique(data["case"][data["y"] == 1])
    latency = []
    before_next = 0
    for case in cases:
        positions = np.flatnonzero((data["y"] == 1) & (data["case"] == case))
        detected = positions[action[positions] > 0]
        if not len(detected):
            continue
        first_detection = stamps[detected[0]]
        latency.append(float(first_detection - stamps[positions[0]]))
        if len(positions) > 1 and first_detection < stamps[positions[1]]:
            before_next += 1
    return dict(
        fraud_cases=len(cases), detected_cases=len(latency), missed_cases=len(cases) - len(latency),
        cases_with_next_attempt=int(sum(np.sum((data["y"] == 1) & (data["case"] == case)) > 1 for case in cases)),
        detected_before_next_attempt_cases=before_next,
        detected_before_next_attempt_recall=before_next / len(cases) if len(cases) else None,
        detected_cases_p50_seconds=float(np.quantile(latency, 0.5)) if latency else None,
        detected_cases_p95_seconds=float(np.quantile(latency, 0.95)) if latency else None,
    )


def queue_summary(at, durations):
    events = []
    for start, duration in zip(at, durations, strict=True):
        if duration > 0:
            events.extend(((float(start), 1), (float(start) + float(duration), -1)))
    if not events:
        return dict(peak_pending=0, time_weighted_mean_pending=0.0, horizon_seconds=0.0, pending_at_end=0)
    events.sort()  # Release before arrival at the same instant: [start,end).
    active = peak = 0
    area = 0.0
    previous = events[0][0]
    for stamp, change in events:
        area += active * (stamp - previous)
        active += change
        peak = max(peak, active)
        previous = stamp
    horizon = events[-1][0] - events[0][0]
    return dict(
        peak_pending=peak,
        time_weighted_mean_pending=area / horizon if horizon else 0.0,
        horizon_seconds=horizon,
        pending_at_end=active,
    )


def delay_summary(data, action):
    response = data["response"]
    delay = data["delay"].astype(np.int64)
    durations = np.where(
        action == 2,
        np.where(response == 1, delay, 86400),
        np.where(action == 1, np.where(response == 2, 600, delay), 0),
    )
    flagged = action > 0
    lawful = (data["y"] == 0) & data["eligible"]
    result = dict(
        requests=int(flagged.sum()),
        timeouts=int((flagged & (response == 2)).sum()),
        cancel_responses=int((flagged & (response == 1)).sum()),
        durations_seconds=durations.tolist(),
        by_action={},
    )
    for name, mask in [
        ("all_instructions", np.ones(len(action), dtype=bool)),
        ("intervened", flagged),
        ("lawful_intervened", lawful & flagged),
    ]:
        result[name] = dict(
            count=int(mask.sum()),
            p50_seconds=float(np.quantile(durations[mask], 0.5)) if mask.any() else None,
            p95_seconds=float(np.quantile(durations[mask], 0.95)) if mask.any() else None,
        )
    for name, mask in [
        ("verify", action == 1),
        ("hold", action == 2),
        ("hard_including_timeout", (action == 2) | ((action == 1) & (response == 2))),
    ]:
        result["by_action"][name] = dict(
            count=int(mask.sum()),
            precision=float(data["y"][mask].mean()) if mask.any() else None,
            lawful_count=int((mask & lawful).sum()),
        )
    return result


def public_timestamps(metadata, expected_ids):
    """Reexecute only frozen public-plan construction, not the monetary executor.

    The interception observes plans before execution. It cannot change RNG state;
    matching the complete ordered ID vector guards source/seed/order agreement.
    """
    from unittest.mock import patch

    from scripts.phase4 import event_policy_world as world

    ids = []
    timestamps = []

    def capture(plan, retain_trace=False):
        for row in plan["instructions"]:
            ids.append(row["instruction_id"])
            timestamps.append(datetime.fromisoformat(row["at"]).timestamp())
        return {"rows": [], "history": []}

    with patch.object(world, "execute_plan", capture):
        world.world(metadata["seed"], metadata["prevalence"], n=metadata["instructions"], stress=metadata["stress"])
    if ids != expected_ids.tolist():
        raise ValueError("public_plan_reconstruction_mismatch")
    return timestamps


def report(output):
    from scripts.phase4.event_policy_run import data_paths, digest, load_data, read, verify, write

    output = Path(output)
    verify(output)
    selected = read(output / "selection.json")["selected"].get("name", "rules")
    groups = {}
    for path in data_paths(output, "audit"):
        data = load_data(path)
        with np.load(output / "predictions" / path.name, allow_pickle=False) as z:
            action = z[selected]
        summary = delay_summary(data, action)
        timestamps = public_timestamps(read(path.with_suffix(".json")), data["instruction"])
        summary["case_detection"] = case_latency_summary(data, action, timestamps)
        summary["simulated_queue"] = queue_summary(timestamps, summary.pop("durations_seconds"))
        groups[path.stem] = summary
    result = dict(
        selected=selected,
        selection_sha256=digest(output / "selection.json"),
        reporting_source_sha256=digest(__file__),
        groups=groups,
        interpretation="Frozen public-plan replay queue with assumed response delays; not production service load or measured prevented loss. Quantiles explicitly separate all instructions and intervened instructions.",
        final_opened=False,
    )
    write(output / "operational-summary.json", result)
    print(json.dumps({"groups": len(groups), "selected": selected, "final_opened": False}))


if __name__ == "__main__":
    import sys

    report(sys.argv[1])
