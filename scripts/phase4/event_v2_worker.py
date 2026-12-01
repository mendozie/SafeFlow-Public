"""One registered stage. Only event_v2_run may launch research computation."""

import argparse
import json
from pathlib import Path

import numpy as np
import psutil

from scripts.phase4.event_policy_projector import FEATURE_NAMES
from scripts.phase4.event_v2_run import digest, read_json, save_json
from scripts.phase4.nr_package_run import validate_registration


def generate(protocol, split, family, prevalence, stress):
    from scripts.phase4.event_world_v2 import world_v2

    arrays, metadata = world_v2(
        protocol["owners_per_group"],
        prevalence,
        protocol["seeds"][split][family],
        split=split,
        stress=stress,
        include_prefix=True,
    )
    n = protocol["rows_per_group"]
    if arrays["X"].shape != (n, 27) or arrays["X_prefix179"].shape != (n, 179):
        raise ValueError("registered_world_shape_mismatch")
    if not np.array_equal(arrays["X"], arrays["X_prefix179"][:, :27], equal_nan=True):
        raise ValueError("aggregate_prefix_parity_failed")
    if len(np.unique(arrays["instruction"])) != n:
        raise ValueError("instruction_identity_collision")
    if np.isinf(arrays["X_prefix179"]).any():
        raise ValueError("infinite_features")
    for key, value in arrays.items():
        if not isinstance(value, np.ndarray) or len(value) != n or value.dtype.hasobject:
            raise ValueError(f"unsafe_or_misaligned_array:{key}")
    return arrays, metadata


def save_world(directory, name, arrays, metadata):
    np.savez_compressed(directory / f"{name}.npz", **arrays)
    save_json(directory / f"{name}.json", metadata)


def development(output, protocol):
    from scripts.phase4.event_v2_control import run_position_control

    target = output / "development"
    worlds, support = {}, []
    for family, seed in enumerate(protocol["seeds"]["development"]):
        arrays, metadata = generate(protocol, "development", family, 0.05, "primary")
        counts = {}
        for name in protocol["controls"]["required_support"]:
            mask = arrays["X"][:, FEATURE_NAMES.index(name)] > 0
            counts[name] = {
                "owners": len(np.unique(arrays["owner"][mask])),
                "fraud_rows": int((mask & arrays["y"].astype(bool)).sum()),
                "lawful_rows": int((mask & ~arrays["y"].astype(bool)).sum()),
            }
        support.append({"seed": seed, "conditions": counts})
        save_world(target, str(seed), arrays, metadata)
        worlds[seed] = {name: arrays[name] for name in ("y", "owner", "position")}
        print(json.dumps({"development_seed": seed, "support": counts}), flush=True)
    phase = run_position_control(
        worlds,
        draws=protocol["controls"]["draws"],
        randomization_seed=protocol["seeds"]["position_randomization"],
        alpha=protocol["controls"]["alpha"],
    )
    passed = phase["status"] == "scoped_pass" and all(
        values["owners"] >= protocol["controls"]["minimum_condition_owners"]
        for group in support
        for values in group["conditions"].values()
    )
    result = {"status": "scoped_pass" if passed else "invalid", "support": support, "position_control": phase}
    save_json(target / "result.json", result)
    return passed


def controls(output, protocol):
    from scripts.phase4.event_v2_control import position_leakage_fixture, random_assignment, run_control

    target = output / "controls"
    worlds, assignments = {}, {}
    private_seeds = iter(protocol["seeds"]["control_labels"])
    for family, seed in enumerate(protocol["seeds"]["control_public"]):
        arrays, metadata = generate(
            protocol, "control_public", family, protocol["controls"]["public_world_prevalence"], "primary"
        )
        save_world(target, str(seed), arrays, metadata)
        worlds[seed] = arrays
        for prevalence in protocol["prevalence"]:
            labels = random_assignment(protocol["owners_per_group"], prevalence, next(private_seeds))
            assignments[(seed, prevalence)] = labels
            np.save(target / f"labels-{seed}-{prevalence}.npy", labels, allow_pickle=False)
        print(json.dumps({"control_world_generated": seed}), flush=True)
    config = dict(draws=protocol["controls"]["draws"], randomization_seed=protocol["seeds"]["randomization"])
    result = run_control(
        worlds,
        assignments,
        **config,
        alpha=protocol["controls"]["alpha"],
        callback=lambda row: print(json.dumps(row), flush=True),
    )
    fixture = position_leakage_fixture(**config)
    save_json(target / "null.json", result)
    save_json(target / "positive-fixture.json", fixture)
    passed = result["status"] == "scoped_pass" and fixture["status"] == "invalid" and fixture["p_value"] <= 0.01
    save_json(
        target / "result.json",
        {
            "status": "scoped_pass" if passed else "invalid",
            "null_status": result["status"],
            "fixture_status": fixture["status"],
        },
    )
    return passed


def training_data(output, protocol):
    for family in range(3):
        for stress in protocol["train_stress"]:
            arrays, metadata = generate(protocol, "train", family, protocol["train_prevalence"], stress)
            save_world(output / "train-data", f"{family}-{stress}", arrays, metadata)
            print(json.dumps({"train_data": [family, stress]}), flush=True)
    return True


def finish_stage(target):
    files = {
        path.relative_to(target).as_posix(): digest(path)
        for path in sorted(target.rglob("*"))
        if path.is_file() and path.name != "manifest.json"
    }
    save_json(target / "manifest.json", {"files": files})


def validate_supervisor(attempt, stage):
    """Allow Windows venv launchers while pinning the live supervisor identity."""
    if attempt["status"] != "running" or attempt["stage"] != stage:
        raise ValueError("registered_supervisor_ancestor_required")
    expected_pid = attempt.get("supervisor_pid")
    expected_time = attempt.get("supervisor_create_time")
    if type(expected_pid) is not int or type(expected_time) not in (int, float):
        raise ValueError("registered_supervisor_ancestor_required")
    if not any(
        process.pid == expected_pid and process.create_time() == expected_time
        for process in psutil.Process().parents()
    ):
        raise ValueError("registered_supervisor_ancestor_required")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stage", required=True)
    args = parser.parse_args()
    output = args.output.resolve(strict=True)
    attempt = read_json(output / "attempts.json")[-1]
    validate_supervisor(attempt, args.stage)
    if digest(output / "registration.json") != attempt["registration_sha256"]:
        raise ValueError("registration_anchor_mismatch")
    validate_registration(
        Path(__file__).resolve().parents[2], output / "protocol.json", read_json(output / "registration.json")
    )
    protocol = read_json(output / "protocol.json")
    if args.stage == "development":
        passed = development(output, protocol)
    elif args.stage == "controls":
        passed = controls(output, protocol)
    elif args.stage == "train-data":
        passed = training_data(output, protocol)
    else:
        from scripts.phase4.event_v2_models import run_model_stage

        passed = run_model_stage(output, protocol, args.stage)
    if passed:
        finish_stage(output / args.stage)
    return 0 if passed else 2


if __name__ == "__main__":
    raise SystemExit(main())
