"""No-fit operating-point analysis of frozen NR03 tuning scores.

The CLI accepts only the pinned historical tuning bundle. It does not fit,
predict, read audit data, or replace the registered thresholds. Pure functions
and an explicit trusted-pin argument let tests use small literal fixtures.
"""

import argparse
import hashlib
import io
import json
import platform
import sys
from pathlib import Path

import numpy as np

COUNTERS = ("tp", "fp", "hard", "ato_tp", "app_tp")
ARRAY_KEYS = ("score", "y", "scenario", "eligible", "owner", "response", "case", "action")
SOURCE_PINS = {
    "protocol.json": "3cda290039310dc6203e3e4ede53a81543ca7a1c172af4f071a51a0644b8c51a",
    "tuning/manifest.json": "52dad3272e37ac1e8233208f90fcacb34b79912630cfc7aaba8e703cc401ffab",
    "tuning/groups.json": "79bb82849ae4d365ed7275594432575c9c54e6cdadf28972e55a9505c0ae51f2",
    "tuning/selection.json": "206e8eeebfb42d315c4b0f88a3ee55a37f4a8cda4b66295c587460431b739f1a",
}
GATES = {
    "ato_recall": 0.5,
    "false_intervention_per1000": 10,
    "hard_per1000": 1,
    "affected_owners_per1000": 50,
    "min_cases": 150,
    "min_app_cases": 50,
    "min_ato_cases": 50,
}
MODEL_KEYS = tuple(f"{representation}-{family}" for family in range(3) for representation in ("A", "B"))


def _validate_groups(groups, threshold):
    if not isinstance(groups, dict) or len(groups) != 4 or not all(isinstance(key, str) for key in groups):
        raise ValueError("expected_four_groups")
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        raise ValueError("invalid_threshold")
    if not np.isfinite(threshold) or not 0 <= threshold <= 1.000001:
        raise ValueError("invalid_threshold")
    for name, data in groups.items():
        if not isinstance(data, dict) or not all(key in data for key in ARRAY_KEYS):
            raise ValueError(f"missing_column:{name}")
        arrays = [data[key] for key in ARRAY_KEYS]
        if not all(isinstance(array, np.ndarray) and array.ndim == 1 for array in arrays):
            raise ValueError(f"invalid_array:{name}")
        if len(data["score"]) == 0:
            raise ValueError(f"empty_group:{name}")
        if any(len(array) != len(data["score"]) for array in arrays):
            raise ValueError(f"unaligned:{name}")
        if any(array.dtype.hasobject for array in arrays):
            raise ValueError(f"invalid_dtype:{name}")
        if data["score"].dtype != np.dtype("float32"):
            raise ValueError(f"score_dtype:{name}")
        if any(data[key].dtype.kind != "b" for key in ("y", "eligible")):
            raise ValueError(f"invalid_dtype:{name}")
        if any(data[key].dtype.kind not in "iu" for key in ("owner", "response", "scenario", "case", "action")):
            raise ValueError(f"invalid_dtype:{name}")
        if not np.isfinite(data["score"]).all() or ((data["score"] < 0) | (data["score"] > 1)).any():
            raise ValueError(f"invalid_score:{name}")
        if not np.isin(data["scenario"], [0, 1, 2]).all() or not np.array_equal(data["y"], data["scenario"] != 0):
            raise ValueError(f"truth_scenario:{name}")
        if (data["owner"] < 0).any() or (data["case"][data["y"]] < 0).any():
            raise ValueError(f"invalid_identity:{name}")
        if not np.isin(data["response"], [0, 1, 2]).all():
            raise ValueError(f"invalid_response:{name}")
        if not np.isin(data["action"], [0, 1]).all():
            raise ValueError(f"invalid_verify_action:{name}")
        if not ((~data["y"]) & data["eligible"]).any():
            raise ValueError(f"empty_lawful:{name}")
        if not (data["scenario"] == 2).any():
            raise ValueError(f"empty_ato:{name}")


def _support(data):
    lawful = (~data["y"]) & data["eligible"]
    fraud_cases = len(np.unique(data["case"][data["y"]]))
    app_cases = len(np.unique(data["case"][data["scenario"] == 1]))
    ato_cases = len(np.unique(data["case"][data["scenario"] == 2]))
    return {
        "rows": len(data["y"]),
        "fraud_rows": int(data["y"].sum()),
        "app_rows": int((data["scenario"] == 1).sum()),
        "ato_rows": int((data["scenario"] == 2).sum()),
        "eligible_lawful_rows": int(lawful.sum()),
        "active_lawful_owners": len(np.unique(data["owner"][lawful])),
        "fraud_cases": fraud_cases,
        "app_cases": app_cases,
        "ato_cases": ato_cases,
        "sample_sufficient": fraud_cases >= 150 and app_cases >= 50 and ato_cases >= 50,
    }


def _series(data, levels):
    eligible = data["eligible"]
    lawful = (~data["y"]) & eligible
    order = np.argsort(-data["score"][eligible], kind="stable")
    scores = data["score"][eligible][order]
    weights = np.column_stack(
        (
            data["y"],
            ~data["y"],
            (~data["y"]) & (data["response"] == 2),
            data["scenario"] == 2,
            data["scenario"] == 1,
        )
    )[eligible][order]
    prefix = np.vstack((np.zeros((1, len(COUNTERS)), np.int64), np.cumsum(weights, axis=0, dtype=np.int64)))
    positions = np.searchsorted(-scores, -levels, side="right")
    counts = np.vstack((np.zeros((1, len(COUNTERS)), np.int64), prefix[positions]))
    _, inverse = np.unique(data["owner"][lawful], return_inverse=True)
    owner_max = np.full(int(inverse.max()) + 1, -np.inf, dtype=np.float32)
    np.maximum.at(owner_max, inverse, data["score"][lawful])
    affected = np.r_[0, np.searchsorted(-np.sort(owner_max)[::-1], -levels, side="right")]
    return {**{name: counts[:, i] for i, name in enumerate(COUNTERS)}, "affected_owners": affected}


def _point(threshold, counts, support):
    groups = {}
    for name, values in counts.items():
        row = {key: int(value) for key, value in values.items()}
        denominators = support[name]
        lawful = denominators["eligible_lawful_rows"]
        owners = denominators["active_lawful_owners"]
        ato = denominators["ato_rows"]
        row.update(
            fn=denominators["fraud_rows"] - row["tp"],
            tn=lawful - row["fp"],
            ato_recall=row["ato_tp"] / ato,
            app_recall=row["app_tp"] / denominators["app_rows"] if denominators["app_rows"] else None,
            recall=row["tp"] / denominators["fraud_rows"],
            precision=row["tp"] / (row["tp"] + row["fp"]) if row["tp"] + row["fp"] else None,
            fp_per1000=1000 * row["fp"] / lawful,
            hard_per1000=1000 * row["hard"] / lawful,
            affected_owners_per1000=1000 * row["affected_owners"] / owners,
            nuisance_passed=(
                1000 * row["fp"] <= 10 * lawful
                and 1000 * row["hard"] <= lawful
                and 1000 * row["affected_owners"] <= 50 * owners
            ),
            ato_50=2 * row["ato_tp"] >= ato,
        )
        groups[name] = row
    return {
        "threshold": float(threshold),
        "groups": groups,
        "nuisance_passed": all(row["nuisance_passed"] for row in groups.values()),
        "joint_ato_50": all(row["ato_50"] for row in groups.values()),
        "min_ato_recall": min(row["ato_recall"] for row in groups.values()),
    }


def frozen_baseline(groups, threshold):
    """Check original float32 actions before inspecting alternative score levels."""
    _validate_groups(groups, threshold)
    counts = {}
    for name, data in groups.items():
        flagged = data["eligible"] & (data["score"] >= threshold)
        if not np.array_equal(flagged.astype(np.int8), data["action"]):
            raise ValueError(f"frozen_action_mismatch:{name}")
        lawful = (~data["y"]) & data["eligible"]
        counts[name] = {
            "tp": int((data["y"] & flagged).sum()),
            "fp": int((lawful & flagged).sum()),
            "hard": int((lawful & flagged & (data["response"] == 2)).sum()),
            "ato_tp": int(((data["scenario"] == 2) & flagged).sum()),
            "app_tp": int(((data["scenario"] == 1) & flagged).sum()),
            "affected_owners": len(np.unique(data["owner"][lawful & flagged])),
        }
    return _point(threshold, counts, {name: _support(data) for name, data in groups.items()})


def analyze_family(groups, frozen_threshold):
    """Analyze one representation with a shared threshold across four groups."""
    frozen = frozen_baseline(groups, frozen_threshold)
    levels = np.unique(np.concatenate([data["score"][data["eligible"]] for data in groups.values()]))[::-1]
    thresholds = np.r_[1.000001, levels.astype(np.float64)]
    support = {name: _support(data) for name, data in groups.items()}
    series = {name: _series(data, levels) for name, data in groups.items()}
    feasible = np.ones(len(thresholds), bool)
    target = np.ones(len(thresholds), bool)
    for name, counts in series.items():
        denominators = support[name]
        feasible &= 1000 * counts["fp"] <= 10 * denominators["eligible_lawful_rows"]
        feasible &= 1000 * counts["hard"] <= denominators["eligible_lawful_rows"]
        feasible &= 1000 * counts["affected_owners"] <= 50 * denominators["active_lawful_owners"]
        target &= 2 * counts["ato_tp"] >= denominators["ato_rows"]

    def point(index):
        return _point(
            thresholds[index], {name: {k: v[index] for k, v in s.items()} for name, s in series.items()}, support
        )

    bad = np.flatnonzero(~feasible)
    reached = np.flatnonzero(target)
    return {
        "candidate_points": len(thresholds),
        "feasible_points": int(feasible.sum()),
        "support": support,
        "frozen": frozen,
        "frozen_actions_parity": True,
        "best_feasible": point(int(np.flatnonzero(feasible)[-1])),
        "first_infeasible": point(int(bad[0])) if len(bad) else None,
        "first_joint_ato_50": point(int(reached[0])) if len(reached) else None,
    }


def _verified_bytes(path, expected, label):
    if not isinstance(expected, str) or len(expected) != 64 or any(char not in "0123456789abcdef" for char in expected):
        raise ValueError(f"invalid_input_pin:{label}")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError(f"input_hash_mismatch:{label}")
    return payload


def _load_source(source_root, pins):
    if set(pins) != set(SOURCE_PINS):
        raise ValueError("invalid_input_pins")
    # Verify all four top-level documents before trusting their contents.
    documents = {name: _verified_bytes(source_root / name, sha, name) for name, sha in pins.items()}
    protocol = json.loads(documents["protocol.json"])
    manifest = json.loads(documents["tuning/manifest.json"])["files"]
    descriptors = json.loads(documents["tuning/groups.json"])["groups"]
    selection = json.loads(documents["tuning/selection.json"])
    expected_protocol = {
        "version": "event-world.v2-cycle1-r1a",
        "prevalence": [0.01, 0.05],
        "tuning_stress": ["primary", "S2"],
        "representations": {"A": "X", "B": "X_prefix179"},
        "fit_schedule": list(MODEL_KEYS),
    }
    if any(protocol.get(key) != value for key, value in expected_protocol.items()):
        raise ValueError("protocol_contract_mismatch")
    if protocol.get("policies", {}).get("model") != {"mode": "ml", "reaction": "verify"}:
        raise ValueError("protocol_policy_mismatch")
    if any(protocol.get("gates", {}).get(key) != value for key, value in GATES.items()):
        raise ValueError("protocol_gates_mismatch")
    rows = protocol.get("rows_per_group")
    if isinstance(rows, bool) or not isinstance(rows, int) or rows <= 0:
        raise ValueError("invalid_protocol_rows")
    for name in ("groups.json", "selection.json"):
        if manifest.get(name) != pins[f"tuning/{name}"]:
            raise ValueError(f"manifest_pin_mismatch:{name}")
    if selection.get("selected") not in ("A", "B") or set(selection.get("models", {})) != set(MODEL_KEYS):
        raise ValueError("selection_contract_mismatch")
    configs = {}
    for key in MODEL_KEYS:
        config = selection["models"][key].get("config", {})
        if (
            set(config) != {"mode", "reaction", "threshold"}
            or config.get("mode") != "ml"
            or config.get("reaction") != "verify"
        ):
            raise ValueError(f"selection_policy_mismatch:{key}")
        threshold = config["threshold"]
        if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
            raise ValueError(f"invalid_threshold:{key}")
        if not np.isfinite(threshold) or not 0 <= threshold <= 1.000001:
            raise ValueError(f"invalid_threshold:{key}")
        configs[key] = threshold
    expected = {
        (family, stress, prevalence): f"{family}-{stress}-{prevalence:g}.npz"
        for family in range(3)
        for stress in ("primary", "S2")
        for prevalence in (0.01, 0.05)
    }
    seen = set()
    if not isinstance(descriptors, list) or len(descriptors) != len(expected):
        raise ValueError("invalid_group_descriptor")
    for descriptor in descriptors:
        key = (descriptor.get("family"), descriptor.get("stress"), descriptor.get("prevalence"))
        if key not in expected or key in seen or descriptor.get("arrays") != expected[key]:
            raise ValueError("invalid_group_descriptor")
        seen.add(key)
    inputs = dict(pins)
    groups = {key: {} for key in MODEL_KEYS}
    # Verified immutable bytes bind each loaded column to its manifest SHA.
    # No frontier is calculated until all twelve bundles have been verified.
    for (family, stress, prevalence), filename in expected.items():
        payload = _verified_bytes(source_root / "tuning" / filename, manifest.get(filename), f"tuning/{filename}")
        inputs[f"tuning/{filename}"] = manifest[filename]
        with np.load(io.BytesIO(payload), allow_pickle=False) as arrays:
            common = {key: arrays[key] for key in ARRAY_KEYS if key not in ("score", "action")}
            for representation in ("A", "B"):
                data = {
                    **common,
                    "score": arrays[f"score_{representation}"],
                    "action": arrays[f"action_{representation}"],
                }
                if len(data["y"]) != rows:
                    raise ValueError(f"protocol_rows_mismatch:{filename}")
                groups[f"{representation}-{family}"][f"{stress}/p{int(prevalence * 100)}"] = data
    return protocol, selection, configs, groups, inputs


def run(source_root, output, *, input_pins=None):
    """Verify a tuning bundle and write report/receipt into a new directory.

    An explicit pin map is a test seam for trusted literal fixtures. The CLI
    exposes no pin override and always uses SOURCE_PINS.
    """
    source_root = Path(source_root).resolve(strict=True)
    requested_output = Path(output)
    if not source_root.is_dir():
        raise ValueError("invalid_source_root")
    if requested_output.exists() or requested_output.is_symlink():
        raise ValueError("invalid_output:must_not_exist")
    output = requested_output.resolve(strict=False)
    if output.is_relative_to(source_root) or source_root.is_relative_to(output) or not output.parent.is_dir():
        raise ValueError("invalid_output:source_overlap_or_missing_parent")
    pins = SOURCE_PINS if input_pins is None else input_pins
    protocol, selection, configs, groups, inputs = _load_source(source_root, pins)
    # Complete all six action checks before examining any alternative threshold.
    for key in MODEL_KEYS:
        frozen_baseline(groups[key], configs[key])
    models = {key: analyze_family(groups[key], configs[key]) for key in MODEL_KEYS}
    runtime = {"python": platform.python_version(), "numpy": np.__version__, "executable": sys.executable}
    report = {
        "schema_version": "bank-feasibility-frontier.v1",
        "pin_profile": "nr03-r1a" if pins == SOURCE_PINS else "literal-fixture",
        "source_root": str(source_root),
        "protocol_version": protocol["version"],
        "input_sha256": inputs,
        "producer_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "runtime": runtime,
        "scope": "tuning only; fixed ML verify; six frozen learners; no audit or bootstrap; not a full RP pass",
        "criterion": "Most permissive tied-score threshold satisfying all three nuisance gates in each of four groups",
        "gates": GATES,
        "fit_count": 0,
        "predict_count": 0,
        "old_thresholds_modified": False,
        "all_frozen_actions_parity": True,
        "support_sufficient_all_groups": all(
            support["sample_sufficient"] for model in models.values() for support in model["support"].values()
        ),
        "source_selected_representation": selection["selected"],
        "models": models,
        "representations": {
            representation: {
                "joint_ato_50_at_nuisance_feasible": all(
                    models[f"{representation}-{family}"]["best_feasible"]["joint_ato_50"] for family in range(3)
                ),
                "minimum_best_feasible_ato_recall": min(
                    models[f"{representation}-{family}"]["best_feasible"]["min_ato_recall"] for family in range(3)
                ),
            }
            for representation in ("A", "B")
        },
    }
    report_bytes = (json.dumps(report, indent=2, allow_nan=False) + "\n").encode("utf-8")
    receipt = {
        "schema_version": "bank-feasibility-frontier-receipt.v1",
        "report_sha256": hashlib.sha256(report_bytes).hexdigest(),
        "report_bytes": len(report_bytes),
        "producer_sha256": report["producer_sha256"],
        "input_sha256": inputs,
        "runtime": runtime,
    }
    receipt_bytes = (json.dumps(receipt, indent=2, allow_nan=False) + "\n").encode("utf-8")
    output.mkdir(exist_ok=False)
    for filename, payload in (("report.json", report_bytes), ("receipt.json", receipt_bytes)):
        with (output / filename).open("xb") as stream:
            stream.write(payload)
        if (output / filename).read_bytes() != payload:
            raise OSError(f"output_readback_mismatch:{filename}")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="New directory; its parent must already exist")
    args = parser.parse_args()
    report = run(args.source_root, args.output)
    print(json.dumps({"output": str(args.output.resolve()), "representations": report["representations"]}))


if __name__ == "__main__":
    main()
