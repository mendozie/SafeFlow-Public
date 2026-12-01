"""Frozen cycle14 data preparation and public training-policy primitives."""

import argparse
import gc
import hashlib
from pathlib import Path

import numpy as np

from safeflow.experiment import digest, write_json
from scripts.phase4.lab_quality_cycle5 import ROOT, read_json
from scripts.phase4.lab_quality_cycle13 import (
    _source_closure,
    load_public_inputs,
)
from scripts.phase4.lab_quality_cycle13 import (
    verify_preparation as verify_parent,
)
from scripts.phase4.lab_quality_instruction import make_instruction_world, project_instruction_observations

PROTOCOL = ROOT / "configs/phase4/lab-quality-cycle14.json"
MODULES = (
    "scripts/phase4/lab_quality_cycle14.py",
    "scripts/phase4/lab_quality_cycle14_fit.py",
    "scripts/phase4/lab_quality_cycle14_supervise.py",
    "scripts/phase4/lab_quality_cycle14_sequence.py",
    "scripts/phase4/lab_quality_cycle14_pauc.py",
)


def profile_index(dataset, world, case, seed, count):
    if count < 1:
        raise ValueError("profile count must be positive")
    value = f"{seed}|{dataset}|{world}|{case}".encode()
    return int.from_bytes(hashlib.sha256(value).digest()[:8], "big") % count


def temporal_case_split(datasets, cases, times, fraction=0.8):
    datasets, cases, times = map(np.asarray, (datasets, cases, times))
    if not 0 < fraction < 1 or not (datasets.shape == cases.shape == times.shape) or times.ndim != 1:
        raise ValueError("invalid temporal case inputs")
    early, late = np.zeros(len(times), bool), np.zeros(len(times), bool)
    audit = {}
    for dataset in np.unique(datasets):
        selected = np.flatnonzero(datasets == dataset)
        ranges = {}
        for i in selected:
            old = ranges.setdefault(str(cases[i]), [times[i], times[i]])
            old[0], old[1] = min(old[0], times[i]), max(old[1], times[i])
        ordered = sorted(ranges, key=lambda key: (ranges[key][0], key))
        if len(ordered) < 2:
            raise ValueError("temporal split needs at least two cases")
        cut = ranges[ordered[min(len(ordered) - 1, max(1, int(len(ordered) * fraction)))]][0]
        train_cases = {key for key, (_, end) in ranges.items() if end < cut}
        held_cases = {key for key, (start, _) in ranges.items() if start >= cut}
        early[selected] = np.isin(cases[selected], list(train_cases))
        late[selected] = np.isin(cases[selected], list(held_cases))
        audit[str(dataset)] = {
            "cutoff": str(cut),
            "early_cases": len(train_cases),
            "heldout_cases": len(held_cases),
            "purged_cases": len(ranges) - len(train_cases) - len(held_cases),
        }
    if not early.any() or not late.any():
        raise ValueError("empty temporal case partition")
    return early, late, audit


def robust_group_weights(worlds, statuses, labels, pilot_scores, heldout, *, minimum=20):
    worlds, statuses, labels, scores, heldout = map(np.asarray, (worlds, statuses, labels, pilot_scores, heldout))
    if not (worlds.shape == statuses.shape == labels.shape == scores.shape == heldout.shape) or labels.ndim != 1:
        raise ValueError("group weights require aligned vectors")
    if heldout.dtype != bool or minimum < 1 or not np.isin(labels, [0, 1]).all():
        raise ValueError("invalid labels, heldout mask or minimum")
    if not np.isfinite(scores[heldout]).all() or ((scores[heldout] < 0) | (scores[heldout] > 1)).any():
        raise ValueError("invalid inner heldout probabilities")
    assignments = np.empty(len(labels), dtype=object)
    losses, details = {}, {}
    for world in np.unique(worlds):
        wm = worlds == world
        merge = any(
            sum(wm & heldout & (statuses == s) & (labels == label)) < minimum
            for s in np.unique(statuses[wm])
            for label in (0, 1)
        )
        groups = (
            [(f"{world}|all", wm)]
            if merge
            else [(f"{world}|{s}", wm & (statuses == s)) for s in np.unique(statuses[wm])]
        )
        for key, mask in groups:
            h = mask & heldout
            if any(sum(h & (labels == label)) < minimum for label in (0, 1)):
                raise ValueError("insufficient inner heldout classes after world merge")
            p = np.clip(scores[h], 1e-7, 1 - 1e-7)
            y = labels[h]
            loss = float((-np.log(p[y == 1]).mean() - np.log1p(-p[y == 0]).mean()) / 2)
            losses[key] = loss
            assignments[mask] = key
            details[key] = {
                "balanced_log_loss": loss,
                "merged_to_world": merge,
                "heldout_rows": int(h.sum()),
                "mass_before": float(mask.sum() * 0.2),
            }
    average = float(np.mean(list(losses.values())))
    factors = {k: float(np.clip(v / max(average, 1e-12), 0.5, 2)) for k, v in losses.items()}
    weights = np.array([0.2 * factors[key] for key in assignments])
    weights *= (0.2 * len(weights)) / weights.sum()
    for key in details:
        details[key].update(factor=factors[key], mass_after=float(weights[assignments == key].sum()))
    increased = any(
        v["balanced_log_loss"] > average and v["mass_after"] > v["mass_before"] + 1e-8 for v in details.values()
    )
    return weights, {
        "groups": details,
        "mean_group_loss": average,
        "changed": not np.allclose(weights, 0.2),
        "hard_group_mass_increased": increased,
        "total_weight": float(weights.sum()),
    }


def register(parent, output):
    parent, output = Path(parent).resolve(), Path(output).resolve()
    if output.exists():
        raise ValueError("cycle14 output already exists")
    old, index = verify_parent(parent)
    protocol = read_json(PROTOCOL)
    baseline = parent / "candidates/instruction_heads_xgb"
    baseline_manifest = read_json(baseline / "manifest.json")
    if digest(baseline / "manifest.json") != protocol["baseline_manifest_sha256"]:
        raise ValueError("unexpected paired baseline manifest")
    for file, field in (("pipeline.joblib", "pipeline_sha256"), ("validation-controls.npz", "controls_sha256")):
        if digest(baseline / file) != baseline_manifest[field]:
            raise ValueError("paired baseline changed")
    if read_json(parent / "selection.json")["selected"] is not None:
        raise ValueError("unexpected previously accepted baseline")
    sources = {path: digest(ROOT / path) for path in _source_closure(MODULES)}
    output.mkdir(parents=True)
    for path in sources:
        target = output / "source-snapshot" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / path).read_bytes())
    (output / "protocol.json").write_bytes(PROTOCOL.read_bytes())
    tracked = [
        "registration.json",
        "worlds-index.json",
        "selection.json",
        "supervision-summary.json",
        "candidates/instruction_heads_xgb/manifest.json",
    ]
    for world in protocol["worlds"]:
        tracked.append(f"worlds/{world}/datasets.json")
    record = {
        "parent": str(parent),
        "parent_registration": old,
        "parent_hashes": {name: digest(parent / name) for name in tracked},
        "source_sha256": sources,
        "protocol_sha256": digest(PROTOCOL),
        "baseline_manifest_sha256": digest(baseline / "manifest.json"),
        "feature_names": old["feature_names"],
        "worlds": list(index),
    }
    write_json(output / "registration.json", record)
    write_json(output / "H14-E.json", protocol["H14-E"])
    return record


def verified(output):
    output = Path(output)
    record = read_json(output / "registration.json")
    if digest(PROTOCOL) != record["protocol_sha256"] or digest(output / "protocol.json") != record["protocol_sha256"]:
        raise ValueError("cycle14 protocol changed")
    for path, expected in record["source_sha256"].items():
        if digest(ROOT / path) != expected or digest(output / "source-snapshot" / path) != expected:
            raise ValueError(f"cycle14 frozen source changed: {path}")
    parent = Path(record["parent"])
    for path, expected in record["parent_hashes"].items():
        if digest(parent / path) != expected:
            raise ValueError(f"cycle14 parent changed: {path}")
    return record, read_json(output / "protocol.json")


def parent_rows(record, world):
    parent = Path(record["parent"])
    rows = read_json(parent / "worlds" / world / "datasets.json")
    for row in rows:
        if digest(parent / "worlds" / world / row["matrix"]) != row["matrix_sha256"]:
            raise ValueError("cycle14 parent matrix changed")
    return rows


def public_inputs(record, world, row):
    old = record["parent_registration"]
    original = read_json(Path(old["cycle7_path"]) / "worlds" / world / "datasets.json")
    paired = next(r for r in original if r["dataset_id"] == row["dataset_id"])
    return load_public_inputs(old["cycle7_path"], old["cycle5_path"], world, paired)


def save_variant(output, arm, world, row, values, audit):
    root = Path(output) / arm / "worlds" / world
    path = root / "matrices" / (row["dataset_id"] + ".npz")
    if path.exists():
        raise ValueError("cycle14 prepared matrix already exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(path, **values)
    audit_path = root / "audits" / (row["dataset_id"] + ".json")
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    write_json(audit_path, audit)
    return {
        "dataset_id": row["dataset_id"],
        "matrix": str(path.relative_to(root)).replace("\\", "/"),
        "matrix_sha256": digest(path),
        "audit": str(audit_path.relative_to(root)).replace("\\", "/"),
        "audit_sha256": digest(audit_path),
        "parent_matrix_sha256": row["matrix_sha256"],
    }


def prepare_a(output, world):
    record, protocol = verified(output)
    if world not in protocol["training_worlds"]:
        raise ValueError("not a registered training world")
    parent = Path(record["parent"])
    if (Path(output) / "A/worlds" / world).exists():
        raise ValueError("world already attempted")
    entries = []
    for row in parent_rows(record, world):
        inputs = public_inputs(record, world, row)
        with np.load(parent / "worlds" / world / row["matrix"], allow_pickle=False) as saved:
            values = {key: saved[key].copy() for key in saved.files}
        train = values["part"] == "train"
        case_profiles = {
            str(case): profile_index(
                row["dataset_id"], world, str(case), protocol["profile_seed"], len(protocol["training_profiles"])
            )
            for case in values["case_ids"][train]
        }
        chosen, private = [], []
        for number, profile in enumerate(protocol["training_profiles"]):
            journal, audit = make_instruction_world(
                inputs["events"],
                inputs["case_ids"],
                inputs["plans"],
                inputs["world"],
                **{**protocol["instruction_world"], **profile["overrides"]},
            )
            for observation in journal:
                case = inputs["case_ids"][observation["event_ids"][0]]
                if case_profiles.get(case) == number:
                    chosen.append(observation)
            private.extend(
                {**a, "profile": profile["name"]}
                for a in audit["private_cases"]
                if case_profiles.get(a["case_id"]) == number
            )
        extra = project_instruction_observations(inputs["events"], chosen)
        values["X"][train, 85:] = extra[train]
        values["times"] = np.asarray(
            [e["occurred_at"].removesuffix("Z") for e in inputs["events"]], dtype="datetime64[us]"
        )
        with np.load(parent / "worlds" / world / row["matrix"], allow_pickle=False) as original:
            if not np.array_equal(values["X"][:, :85], original["X"][:, :85], equal_nan=True):
                raise ValueError("base 85 changed")
            if not np.array_equal(values["X"][~train], original["X"][~train], equal_nan=True):
                raise ValueError("nontrain instruction features changed")
            for key in ("part", "observed_labels", "is_fraud", "event_ids", "case_ids"):
                if not np.array_equal(values[key], original[key]):
                    raise ValueError("paired identities changed")
        entries.append(
            save_variant(
                output,
                "A",
                world,
                row,
                values,
                {
                    "profile_assignment": case_profiles,
                    "private_generation_audit": private,
                    "train_rows": int(train.sum()),
                    "base85_and_nontrain_preserved": True,
                },
            )
        )
        del inputs, values, extra, private, chosen
        gc.collect()
    write_json(Path(output) / "A/worlds" / world / "datasets.json", entries)
    return {"world": world, "datasets": len(entries)}


def prepare_c(output):
    from scripts.phase4.lab_quality_cycle14_sequence import frozen_sequence_features, train_sequence_features

    record, protocol = verified(output)
    parent = Path(record["parent"])
    if (Path(output) / "C").exists():
        raise ValueError("sequence preparation already attempted")
    streams, lookup = [], {}
    for world in protocol["training_worlds"]:
        for row in parent_rows(record, world):
            inputs = public_inputs(record, world, row)
            with np.load(parent / "worlds" / world / row["matrix"], allow_pickle=False) as saved:
                mask = saved["part"] == "train"
            key = world + "|" + row["dataset_id"]
            streams.append({"key": key, "events": inputs["events"], "train_mask": mask})
            lookup[key] = (world, row)
            del inputs
    projected, state, audit = train_sequence_features(streams, event_weight=0.2)
    (Path(output) / "C").mkdir(parents=True)
    write_json(Path(output) / "C/sequence-state.json", state)
    write_json(Path(output) / "C/sequence-audit.json", audit)
    entries = {world: [] for world in protocol["worlds"]}

    def save(world, row, events, train_extra=None, train_mask=None):
        extra = frozen_sequence_features(events, state)
        if train_extra is not None:
            extra[train_mask] = train_extra[train_mask]
        with np.load(parent / "worlds" / world / row["matrix"], allow_pickle=False) as saved:
            values = {key: saved[key].copy() for key in saved.files}
        values["X"] = np.column_stack([values["X"], extra])
        entries[world].append(
            save_variant(
                output,
                "C",
                world,
                row,
                values,
                {
                    "rows": len(events),
                    "old97_preserved": True,
                    "sequence_state_sha256": digest(Path(output) / "C/sequence-state.json"),
                    "rows_with_any_history": int(np.any(extra[:, 4:] == 0, axis=1).sum()),
                },
            )
        )

    for stream in streams:
        world, row = lookup[stream["key"]]
        save(world, row, stream["events"], projected[stream["key"]], stream["train_mask"])
    del streams, projected
    gc.collect()
    for world in protocol["worlds"]:
        if world not in protocol["training_worlds"]:
            for row in parent_rows(record, world):
                inputs = public_inputs(record, world, row)
                save(world, row, inputs["events"])
        write_json(Path(output) / "C/worlds" / world / "datasets.json", entries[world])
    return audit


def freeze_preparation(output):
    record, protocol = verified(output)
    files = {}
    for arm, worlds in (("A", protocol["training_worlds"]), ("C", protocol["worlds"])):
        for world in worlds:
            root = Path(output) / arm / "worlds" / world
            files[f"{arm}/worlds/{world}/datasets.json"] = digest(root / "datasets.json")
            for row in read_json(root / "datasets.json"):
                for key in ("matrix", "audit"):
                    if digest(root / row[key]) != row[key + "_sha256"]:
                        raise ValueError("prepared artifact changed")
                    files[str((root / row[key]).relative_to(output)).replace("\\", "/")] = row[key + "_sha256"]
    for path in ("C/sequence-state.json", "C/sequence-audit.json"):
        files[path] = digest(Path(output) / path)
    target = Path(output) / "preparation.json"
    if target.exists():
        raise ValueError("preparation already frozen")
    write_json(target, {"files": files, "registration_sha256": digest(Path(output) / "registration.json")})
    return {"files": len(files)}


def verify_preparation(output):
    record, protocol = verified(output)
    frozen = read_json(Path(output) / "preparation.json")
    if frozen["registration_sha256"] != digest(Path(output) / "registration.json"):
        raise ValueError("registration changed after preparation")
    for path, expected in frozen["files"].items():
        if digest(Path(output) / path) != expected:
            raise ValueError(f"cycle14 prepared data changed: {path}")
    return record, protocol


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--register", nargs=2)
    parser.add_argument("--prepare-a", nargs=2)
    parser.add_argument("--prepare-c", type=Path)
    parser.add_argument("--freeze", type=Path)
    args = parser.parse_args()
    if args.register:
        register(*args.register)
    elif args.prepare_a:
        print(prepare_a(Path(args.prepare_a[0]), args.prepare_a[1]))
    elif args.prepare_c:
        print(prepare_c(args.prepare_c))
    elif args.freeze:
        print(freeze_preparation(args.freeze))


if __name__ == "__main__":
    main()
