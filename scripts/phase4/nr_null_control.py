"""NR-01 diagnostic null control. No estimator, fraud-quality or final access."""

import json
import time
from datetime import timedelta
from hashlib import sha256
from math import isclose
from pathlib import Path
from random import Random

import numpy as np

from scripts.phase4.event_policy_projector import FEATURE_NAMES
from scripts.phase4.event_policy_world import START, execute_plan

VERSION = "nr01-diagnostic-null.v2"
FUNDING_NAMES = ("own_topup", "salary", "bank_credit")


def case_count(owners, prevalence):
    if type(owners) is not int or owners < 1 or not 0 <= prevalence <= 0.15:
        raise ValueError("invalid_assignment_configuration")
    count = owners * 20 * prevalence
    rounded = round(count)
    if not isclose(count, rounded, abs_tol=1e-9) or rounded % 3:
        raise ValueError("diagnostic_count_not_representable")
    return rounded // 3


def assign_labels(owners, prevalence, seed):
    """Return private diagnostic labels, never detector inputs."""
    cases = case_count(owners, prevalence)
    rng = Random(f"nr01-v2-private:{seed}")
    labels = np.zeros((owners, 20), dtype=bool)
    for owner in rng.sample(range(owners), cases):
        labels[owner, rng.sample(range(20), 3)] = True
    return labels


def public_plan(seed, owner):
    """Public lawful/urgent nuisance mixture; no private assignment arguments."""
    rng = Random(f"nr01-v2-public:{seed}:{owner}")
    owner_id = f"{seed}-owner-{owner}"
    urgent = rng.random() < 0.12
    typical = rng.choice((20000, 70000, 200000))
    funding_type = rng.choices(FUNDING_NAMES, weights=(0.35, 0.35, 0.30))[0]
    known = [f"known-{owner}-{k}" for k in range(10)]
    instructions = []
    for j in range(20):
        target = 10 <= j < 13
        fast = urgent and target
        day = 15 + (j - 10) / 1440 if fast else 1 + j * 1.4
        if j == 9:
            day = 14.99
        at = START + timedelta(days=day, hours=8 + owner % 10)
        amount = max(100, int(typical * rng.uniform(0.3, 2.5) * (rng.uniform(2, 5) if fast else 1)))
        on_credit = rng.random() < 0.20
        response_rng = Random(f"nr01-v2-response:{seed}:{owner}:{j}")
        instruction = dict(
            instruction_id=f"{seed}-{owner}-{j}",
            at=at.isoformat(),
            amount_minor=amount,
            operation_kind="purchase" if on_credit else "transfer",
            account_id="credit" if on_credit else "cash",
            recipient_id=f"payee-{rng.randrange(200)}",
            recipient_new=rng.random() < (0.8 if fast else 0.15),
            device_changed=rng.random() < 0.04,
            response=response_rng.choices(("confirm", "cancel", "timeout"), weights=(90, 5, 5))[0],
            response_delay=response_rng.randint(30, 180),
        )
        if j == 9:
            instruction["funding"] = dict(inflow_type=funding_type, amount_minor=1_000_000)
        instruction["recipient_id"] = f"new-{seed}-{owner}-{j}" if instruction["recipient_new"] else rng.choice(known)
        known.append(instruction["recipient_id"])
        instructions.append(instruction)
    instructions.sort(key=lambda row: row["at"])
    return dict(
        owner_id=owner_id,
        initial_cash_minor=10_000_000,
        initial_known_recipients=[f"known-{owner}-{k}" for k in range(10)],
        instructions=instructions,
    )


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def generate_public(seed, owners=3000, callback=None):
    if type(owners) is not int or owners < 1:
        raise ValueError("positive_owner_count_required")
    hashes = {name: sha256() for name in ("plans", "history", "money")}
    values = {
        name: []
        for name in (
            "X",
            "sequence",
            "owner",
            "position",
            "time_days",
            "funding",
            "account",
            "eligible",
            "response",
            "delay",
            "instruction",
        )
    }
    for owner in range(owners):
        plan = public_plan(seed, owner)
        executed = execute_plan(plan, retain_trace=True)
        hashes["plans"].update(_canonical(plan))
        hashes["history"].update(_canonical(executed["history"]))
        hashes["money"].update(_canonical({name: executed[name] for name in ("cash_final_minor", "credit")}))
        by_id = {row["instruction_id"]: row for row in plan["instructions"]}
        funding_name = next(row["funding"]["inflow_type"] for row in plan["instructions"] if "funding" in row)
        for position, row in enumerate(executed["rows"]):
            instruction = by_id[row["instruction_id"]]
            draw = instruction.get("funding", {}).get("inflow_type") == "bank_credit"
            values["X"].append([np.nan if row["features"][f] is None else row["features"][f] for f in FEATURE_NAMES])
            values["sequence"].append(row["sequence"])
            values["owner"].append(owner)
            values["position"].append(position)
            values["time_days"].append((START.fromisoformat(row["at"]) - START).total_seconds() / 86400)
            values["funding"].append(FUNDING_NAMES.index(funding_name))
            values["account"].append(int(draw or instruction["account_id"] == "credit"))
            values["eligible"].append(row["eligible"])
            values["response"].append(("confirm", "cancel", "timeout").index(row["response"]))
            values["delay"].append(row["response_delay"])
            values["instruction"].append(row["instruction_id"])
        if callback and ((owner + 1) % 100 == 0 or owner + 1 == owners):
            callback({"stage": "public_generation", "seed": seed, "owners_done": owner + 1, "owners": owners})
    dtypes = dict(
        X=np.float64,
        sequence=np.float32,
        owner=np.int32,
        position=np.int8,
        time_days=np.float64,
        funding=np.int8,
        account=np.int8,
        eligible=bool,
        response=np.int8,
        delay=np.int32,
    )
    arrays = {name: np.asarray(rows, dtype=dtypes.get(name)) for name, rows in values.items()}
    public_hashes = {name: digest.hexdigest() for name, digest in hashes.items()}
    for name, array in arrays.items():
        public_hashes[name] = sha256(array.tobytes()).hexdigest()
    return arrays, {
        "version": VERSION,
        "seed": seed,
        "owners": owners,
        "rows": owners * 20,
        "label_semantics": "independent_diagnostic_control_only",
        "public_hashes": public_hashes,
        "feature_names": list(FEATURE_NAMES),
    }


def validate_protocol(protocol):
    from scripts.phase4.nr_null_stats import panel_contract

    config = protocol.get("null_control", {})
    if config.get("panel_contract") != panel_contract():
        raise ValueError("registered_panel_contract_required")
    seeds = config.get("public_seeds", [])
    if len(seeds) != 3 or len(set(seeds)) != 3 or any(type(seed) is not int for seed in seeds):
        raise ValueError("three_distinct_registered_public_seeds_required")
    if config.get("owners_per_world") != 3000 or config.get("prevalences") != [0.01, 0.05]:
        raise ValueError("registered_sample_budget_mismatch")
    if config.get("draws") != 1999 or config.get("alpha") != 0.01 or type(config.get("randomization_seed")) is not int:
        raise ValueError("registered_statistical_budget_mismatch")
    private_seeds = []
    for seed in seeds:
        for prevalence in config["prevalences"]:
            private = config.get("private_seeds", {}).get(str(seed), {}).get(str(prevalence))
            if type(private) is not int:
                raise ValueError("registered_private_seed_required")
            private_seeds.append(private)
    if len(set(private_seeds)) != 6:
        raise ValueError("distinct_private_group_seeds_required")
    return config


def _write_json(path, value):
    with Path(path).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def _save_arrays(path, arrays):
    with Path(path).open("xb") as stream:
        np.savez_compressed(stream, **arrays)
    return sha256(Path(path).read_bytes()).hexdigest()


def main(argv=None):
    import argparse

    from scripts.phase4.nr_null_stats import position_leakage_fixture, run_control

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--protocol", type=Path, required=True)
    args = parser.parse_args(argv)
    protocol_bytes = args.protocol.read_bytes()
    protocol_hash = sha256(protocol_bytes).hexdigest()
    config = validate_protocol(json.loads(protocol_bytes))
    if args.output.exists() and any(args.output.iterdir()):
        raise ValueError("fresh_output_directory_required")
    args.output.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()

    def progress(value):
        print(json.dumps({**value, "worker_elapsed_seconds": time.monotonic() - started}), flush=True)

    # All main assignments are committed before any main public execution.
    assignments = {}
    for seed in config["public_seeds"]:
        for prevalence in config["prevalences"]:
            private_seed = config["private_seeds"][str(seed)][str(prevalence)]
            labels = assign_labels(config["owners_per_world"], prevalence, private_seed)
            assignments[(seed, prevalence)] = labels
            target = args.output / f"labels-{seed}-{prevalence}.npz"
            digest = _save_arrays(target, {"diagnostic_label": labels})
            _write_json(
                target.with_suffix(".json"),
                {
                    "public_seed": seed,
                    "private_seed": private_seed,
                    "prevalence": prevalence,
                    "sha256": digest,
                    "shape": list(labels.shape),
                    "label_semantics": "diagnostic_control_only_not_fraud_truth",
                },
            )
    progress({"stage": "private_assignments_committed", "groups": len(assignments)})
    fixture = position_leakage_fixture(draws=config["draws"], randomization_seed=config["randomization_seed"])
    _write_json(args.output / "position-leakage-fixture.json", fixture)
    if fixture["status"] != "invalid" or fixture["p_value"] > config["alpha"]:
        _write_json(
            args.output / "report.json",
            {
                "status": "inconclusive",
                "reason": "positive_fixture_not_rejected",
                "fits": 0,
                "protocol_sha256": protocol_hash,
                "main_generation_started": False,
            },
        )
        return 2
    progress({"stage": "positive_fixture_passed", "p_value": fixture["p_value"]})
    worlds = {}
    metadata = {}
    for seed in config["public_seeds"]:
        public, meta = generate_public(seed, owners=config["owners_per_world"], callback=progress)
        worlds[seed], metadata[str(seed)] = public, meta
        target = args.output / f"public-{seed}.npz"
        meta["sha256"] = _save_arrays(target, public)
        _write_json(target.with_suffix(".json"), meta)
        progress({"stage": "public_saved", "seed": seed, "sha256": meta["sha256"]})
    report = run_control(
        worlds,
        assignments,
        draws=config["draws"],
        randomization_seed=config["randomization_seed"],
        alpha=config["alpha"],
        callback=progress,
    )
    if args.protocol.read_bytes() != protocol_bytes:
        raise ValueError("protocol_changed_during_execution")
    report.update(
        version=VERSION,
        protocol_sha256=protocol_hash,
        public_metadata=metadata,
        assignment_before_public_execution=True,
        positive_fixture_p_value=fixture["p_value"],
        total_worker_seconds=time.monotonic() - started,
        final_access=False,
        private_label_semantics="diagnostic_control_only_not_fraud_truth",
    )
    _write_json(args.output / "report.json", report)
    progress({"stage": "complete", "status": report["status"], "p_value": report["p_value"]})
    return 0 if report["status"] == "scoped_pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
