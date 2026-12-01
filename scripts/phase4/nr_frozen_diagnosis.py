"""Bounded offline diagnosis of the approved frozen M3-0 experiment."""

import argparse
import csv
import hashlib
import importlib
import json
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from random import Random
from types import ModuleType

import numpy as np

SELECTED = "M3-0"
ARCHIVE_INPUT_MANIFEST_SHA256 = "53d9ae7fc66b708186c5b4db115cc14c768aaee2d1c29585da84dcc6197d78f0"
POLICY = {"mode": "hybrid", "strength": 4, "reaction": "verify", "threshold": 0.7729843924939646}
ARCHIVE_ANCHORS = {
    "registration.json": "d3a3553d17f9dc5cebb86a899d8c5beb798758e7f4220c60ab9c76a819829135",
    "protocol.json": "266251128b3c87408c359df514e19d152a76efc51be97afb12de9e1b58b3e030",
    "selection.json": "e4ddfe86127b4df564cf77f4f5d09f123a5cec7290c86f13c072c30796be1e76",
    "results.json": "07eeb96f50586976920fb4502743d52ec5f7a5946bb22412fdea95099edbd543",
}
ARRAY_KEYS = {
    "X",
    "sequence",
    "y",
    "scenario",
    "owner",
    "instruction",
    "eligible",
    "response",
    "delay",
    "observed",
    "case",
}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inside(root, relative):
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("manifest_path_escape")
    return path


def verify_sources(snapshot, sources):
    """Bind a source tree to its recorded manifest before importing it."""
    for name, expected in sources.items():
        path = inside(snapshot, name)
        if not path.is_file() or digest(path) != expected:
            raise ValueError("source_changed:" + name)
    return True


@contextmanager
def frozen_modules(snapshot, sources):
    """Import the archived namespace in isolation and restore the caller afterwards."""
    snapshot = Path(snapshot).resolve()
    verify_sources(snapshot, sources)
    roots = ("bank", "scripts", "safeflow")
    previous = {
        name: module
        for name, module in sys.modules.items()
        if any(name == root or name.startswith(root + ".") for root in roots)
    }
    bytecode_before = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    for name in previous:
        del sys.modules[name]
    try:
        for name in (*roots, "scripts.phase4"):
            module = ModuleType(name)
            module.__path__ = [str(snapshot.joinpath(*name.split(".")))]
            module.__package__ = name
            sys.modules[name] = module
        world = importlib.import_module("scripts.phase4.event_policy_world")
        metrics = importlib.import_module("scripts.phase4.event_policy_metrics")
        projector = importlib.import_module("scripts.phase4.event_policy_projector")
        for name, module in tuple(sys.modules.items()):
            if any(name == root or name.startswith(root + ".") for root in roots):
                source = getattr(module, "__file__", None)
                if source and not Path(source).resolve().is_relative_to(snapshot):
                    raise ValueError("frozen_import_origin_mismatch:" + name)
        yield world, metrics, projector
    finally:
        for name in tuple(sys.modules):
            if any(name == root or name.startswith(root + ".") for root in roots):
                del sys.modules[name]
        sys.modules.update(previous)
        sys.dont_write_bytecode = bytecode_before


def load_arrays(path):
    with np.load(path, allow_pickle=False) as archive:
        return {key: archive[key] for key in archive.files}


def verify_archive(archive):
    """Verify approved artifacts without loading a model or executing the world."""
    archive = Path(archive).resolve()
    for name, expected in ARCHIVE_ANCHORS.items():
        if digest(inside(archive, name)) != expected:
            raise ValueError("archive_anchor_mismatch:" + name)
    registration = read(archive / "registration.json")
    if len(registration["sources"]) != 33:
        raise ValueError("snapshot_source_count_mismatch")
    verify_sources(archive / "source-snapshot", registration["sources"])
    if digest(archive / "recovery.json") != registration["recovery_sha256"]:
        raise ValueError("recovery_changed")
    protocol = read(archive / "protocol.json")
    descriptor = read(archive / "native-deployment/deployment.json")
    selection = read(archive / "selection.json")
    if (
        selection["selected"]["name"] != SELECTED
        or selection["selected"]["config"] != POLICY
        or descriptor["selected"] != SELECTED
        or descriptor["policy"] != POLICY
        or descriptor["feature_names"] != protocol["recipe_features"]["M3"]
        or descriptor["feature_names"] != protocol["current_features"]
        or descriptor["input_dtype"] != "float64"
        or descriptor["missing"] != "NaN"
        or descriptor["xgboost_version"] != protocol["versions"]["xgboost"]
        or descriptor["model_format"] != "xgboost_ubj"
        or not descriptor["reload_parity"]["bit_exact"]
    ):
        raise ValueError("native_contract_mismatch")
    for field, name in (
        ("protocol_sha256", "protocol.json"),
        ("selection_sha256", "selection.json"),
        ("results_sha256", "results.json"),
    ):
        if descriptor[field] != digest(archive / name):
            raise ValueError("native_binding_mismatch:" + field)
    if descriptor["projector_sha256"] != registration["sources"]["scripts/phase4/event_policy_projector.py"]:
        raise ValueError("native_projector_mismatch")
    model = archive / "native-deployment/model.ubj"
    if (
        digest(model) != descriptor["model_sha256"]
        or descriptor["model_sha256"] != "49985548e9ac6a2cf98efe26316cd586cc7569c38dfe80bdd5625de5598255ae"
    ):
        raise ValueError("native_model_changed")
    state = read(archive / "models/M3-0/state.json")
    if digest(archive / "models/M3-0/model.joblib") != state["model_sha256"]:
        raise ValueError("original_model_changed")
    paths = sorted((archive / "data/audit").glob("*.npz"))
    expected = {
        f"{family}-{prevalence}-{stress}"
        for family in range(3)
        for prevalence in (0.01, 0.05)
        for stress in ("primary", "S1", "S2", "S3", "S4")
    }
    if {path.stem for path in paths} != expected:
        raise ValueError("audit_group_coverage_mismatch")
    files = {
        archive / name
        for name in (
            *ARCHIVE_ANCHORS,
            "recovery.json",
            "native-deployment/deployment.json",
            "native-deployment/model.ubj",
            "models/M3-0/state.json",
            "models/M3-0/model.joblib",
        )
    }
    files.update(inside(archive / "source-snapshot", name) for name in registration["sources"])
    for split, count in (("audit", 30), ("tuning", 6), ("null", 2)):
        data_paths = sorted((archive / "data" / split).glob("*.npz"))
        if len(data_paths) != count:
            raise ValueError("data_group_count_mismatch:" + split)
        for path in data_paths:
            meta_path = path.with_suffix(".json")
            if digest(path) != read(meta_path)["sha256"]:
                raise ValueError("data_changed:" + str(path.relative_to(archive)))
            files.update((path, meta_path))
    for path in paths:
        prediction = archive / "predictions" / path.name
        if not prediction.is_file():
            raise ValueError("prediction_missing:" + path.stem)
        files.add(prediction)
    hashes = {str(path.relative_to(archive)).replace("\\", "/"): digest(path) for path in sorted(files)}
    # The external baseline was captured before NR-02 scoring. Sidecars alone
    # cannot detect a coordinated edit of the array and its self-reported digest.
    manifest = Path(__file__).resolve().parents[2] / "docs/phase4/NR01_NR02_ARCHIVE_HASHES.json"
    if digest(manifest) != ARCHIVE_INPUT_MANIFEST_SHA256:
        raise ValueError("trusted_archive_manifest_changed")
    if hashes != read(manifest)["files"]:
        raise ValueError("trusted_archive_hash_mismatch")
    return dict(
        protocol=protocol,
        descriptor=descriptor,
        registration=registration,
        selection=selection,
        results=read(archive / "results.json"),
        paths=paths,
        hashes=hashes,
    )


def validate_group(data, metadata, names):
    rows = metadata["instructions"]
    if set(data) != ARRAY_KEYS or data["X"].shape != (rows, len(names)) or data["sequence"].shape != (rows, 32, 4):
        raise ValueError("saved_data_schema_mismatch")
    if data["X"].dtype != np.dtype("float64") or data["sequence"].dtype != np.dtype("float32"):
        raise ValueError("saved_data_dtype_mismatch")
    if any(data[key].shape != (rows,) for key in ARRAY_KEYS - {"X", "sequence"}):
        raise ValueError("saved_data_row_count_mismatch")
    if len(np.unique(data["instruction"])) != rows or len(np.unique(data["owner"])) != metadata["owners"]:
        raise ValueError("saved_identity_coverage_mismatch")
    fraud = data["y"].astype(bool)
    if (
        not np.isin(data["y"], [0, 1]).all()
        or not np.isin(data["scenario"], [0, 1, 2]).all()
        or not np.array_equal(fraud, data["scenario"] > 0)
        or not np.array_equal(data["case"][fraud], data["owner"][fraud])
        or not np.all(data["case"][~fraud] == -1)
    ):
        raise ValueError("private_truth_contract_mismatch")


def verify_decisions(data, scores, expected, metrics, saved_metrics, config, require_quality=True):
    if scores.shape != data["y"].shape or expected.shape != data["y"].shape:
        raise ValueError("audit_score_or_action_shape_mismatch")
    if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
        raise ValueError("invalid_probability_scores")
    action = metrics.actions(data, config, scores)
    if not np.array_equal(action, expected):
        raise ValueError("audit_action_parity_failed")
    current = metrics.metrics(data, action, require_quality=require_quality)
    for key in current:
        if current[key] != saved_metrics[key]:
            raise ValueError("audit_metric_parity_failed:" + key)
    return action, current


def private_categories(seed, stress, data):
    """Recover archived RNG categories only for offline diagnosis, never model input."""
    result = {}
    for owner in np.unique(data["owner"]):
        scenario_values = data["scenario"][data["owner"] == owner]
        scenario = int(scenario_values.max())
        rng = Random(seed * 100003 + int(owner))
        urgent = rng.random() < 0.12
        no_shift = rng.random() < (2 / 3 if stress == "S3" else 1 / 3)
        changed = scenario == 2 or (scenario == 1 and not no_shift)
        rng.choice((20000, 70000, 200000))
        funding = rng.choices(
            ("own_topup", "salary", "bank_credit"),
            weights=(0.35, 0.35, 0.30) if stress == "S4" or not changed else (0.25, 0.15, 0.60),
        )[0]
        result[int(owner)] = dict(
            scenario=scenario, urgent=urgent, app_no_shift=no_shift if scenario == 1 else None, funding_type=funding
        )
    return result


def example_owners(categories, group, limit=5):
    """Choose independently of scores/actions by a fixed hash within five categories."""
    buckets = {name: [] for name in ("app_no_shift", "app_shift", "ato", "lawful_urgent", "lawful_regular")}
    for owner, category in categories.items():
        label = (
            ("app_no_shift" if category["app_no_shift"] else "app_shift")
            if category["scenario"] == 1
            else ("ato" if category["scenario"] == 2 else "lawful_urgent" if category["urgent"] else "lawful_regular")
        )
        buckets[label].append(owner)
    selected = {}
    for label, owners in buckets.items():
        if owners:
            owner = min(owners, key=lambda value: hashlib.sha256(f"NR02|{group}|{value}".encode()).digest())
            selected[owner] = label
    return dict(list(selected.items())[:limit])


def reconstruct_group(world, data, metadata, scores, action, group, example_limit=5):
    """Replay exactly one existing world and compare all eleven arrays before reporting."""
    categories = private_categories(metadata["seed"], metadata["stress"], data)
    selected = example_owners(categories, group, example_limit)
    examples = []
    executor = world.execute_plan

    def capture(plan, *, retain_trace=False):
        owner = int(plan["owner_id"].rsplit("-", 1)[1])
        executed = executor(plan, retain_trace=owner in selected)
        if owner in selected:
            positions = np.flatnonzero(data["owner"] == owner)
            fraud_positions = positions[data["y"][positions].astype(bool)]
            position = (
                int(fraud_positions[0])
                if len(fraud_positions)
                else next(int(index) for index in positions if data["instruction"][index].endswith("-10"))
            )
            instruction = str(data["instruction"][position])
            attempt = next(
                event
                for event in executed["history"]
                if event["kind"] == "attempt" and event["instruction_id"] == instruction
            )
            prefix = [
                event
                for event in executed["history"]
                if (event["at"], event["sequence"]) < (attempt["at"], attempt["sequence"])
            ]
            examples.append(
                dict(
                    group=group,
                    owner=owner,
                    category=selected[owner],
                    private=categories[owner],
                    instruction=instruction,
                    timestamp=attempt["at"],
                    pre_decision_prefix=prefix,
                    features={
                        name: None if np.isnan(value) else float(value)
                        for name, value in zip(world.FEATURE_NAMES, data["X"][position], strict=True)
                    },
                    score=float(scores[position]),
                    action=int(action[position]),
                    eligible=bool(data["eligible"][position]),
                    attempts=[
                        dict(
                            instruction=str(data["instruction"][index]),
                            truth=int(data["y"][index]),
                            score=float(scores[index]),
                            action=int(action[index]),
                            eligible=bool(data["eligible"][index]),
                        )
                        for index in positions
                    ],
                )
            )
        # Avoid retaining full journals in world metadata. The eleven arrays are unchanged.
        executed["history"] = []
        return executed

    world.execute_plan = capture
    try:
        reconstructed, replay_meta = world.world(
            metadata["seed"], metadata["prevalence"], n=metadata["instructions"], stress=metadata["stress"]
        )
    finally:
        world.execute_plan = executor
    verify_array_parity(data, reconstructed)
    urgent_lawful = sum(category["urgent"] and category["scenario"] == 0 for category in categories.values())
    if urgent_lawful != replay_meta["lawful_urgent_owners"] or urgent_lawful != metadata["lawful_urgent_owners"]:
        raise ValueError("private_category_reconstruction_mismatch")
    result = {}
    labels = {
        "app_no_shift": lambda category: category["scenario"] == 1 and category["app_no_shift"],
        "app_shift": lambda category: category["scenario"] == 1 and not category["app_no_shift"],
        "lawful_urgent": lambda category: category["scenario"] == 0 and category["urgent"],
    }
    labels.update(
        {
            "funding_" + funding: lambda category, value=funding: category["funding_type"] == value
            for funding in ("bank_credit", "salary", "own_topup")
        }
    )
    for label, predicate in labels.items():
        owners = [owner for owner, category in categories.items() if predicate(category)]
        mask = np.isin(data["owner"], owners)
        fraud = mask & data["y"].astype(bool)
        result[label] = dict(
            owners=len(owners),
            rows=int(mask.sum()),
            fraud_rows=int(fraud.sum()),
            detected_fraud_rows=int((fraud & (action > 0)).sum()),
            ineligible_fraud_rows=int((fraud & ~data["eligible"]).sum()),
            scores=score_summary(scores[fraud], POLICY["threshold"]),
        )
    return dict(array_parity=True, arrays_compared=sorted(data), private_cohorts=result), examples


def feature_coverage(data, names):
    y = data["y"].astype(bool)
    masks = {"fraud": y, "lawful": ~y, "eligible_fraud": y & data["eligible"]}
    return {
        label: {
            name: dict(
                rows=int(mask.sum()),
                missing=int(np.isnan(data["X"][mask, index]).sum()),
                positive=int((data["X"][mask, index] > 0).sum()),
            )
            for index, name in enumerate(names)
        }
        for label, mask in masks.items()
    }


def null_position_summary(data, names):
    """Inspect the already-viewed historical negative control without inference."""
    positions = np.array([int(str(value).rsplit("-", 1)[1]) for value in data["instruction"]])
    y = data["y"].astype(bool)
    positives = sorted(int(value) for value in np.unique(positions[y]))
    counts = {
        str(position): dict(
            rows=int((positions == position).sum()),
            fraud=int(((positions == position) & y).sum()),
            lawful=int(((positions == position) & ~y).sum()),
        )
        for position in np.unique(positions)
    }
    history = data["X"][:, names.index("history_count_30d")]
    fraud_history = history[y]
    proxy = dict(
        fraud_min=float(fraud_history.min()) if len(fraud_history) else None,
        fraud_max=float(fraud_history.max()) if len(fraud_history) else None,
        lawful_in_fraud_range=0,
        lawful_rows=int((~y).sum()),
        lawful_fraction_in_fraud_range=None,
    )
    if len(fraud_history):
        proxy["lawful_in_fraud_range"] = int(
            (~y & (history >= fraud_history.min()) & (history <= fraud_history.max())).sum()
        )
        if proxy["lawful_rows"]:
            proxy["lawful_fraction_in_fraud_range"] = proxy["lawful_in_fraud_range"] / proxy["lawful_rows"]
    funding = {}
    for name in ("bank_credit_inflow_24h", "salary_inflow_24h", "own_topup_inflow_24h", "available_minor"):
        if name in names:
            values = data["X"][:, names.index(name)]
            funding[name] = dict(
                fraud_positive=int((y & (values > 0)).sum()),
                lawful_positive=int((~y & (values > 0)).sum()),
                missing=int(np.isnan(values).sum()),
            )
    return dict(
        rows=len(y),
        fraud_rows=int(y.sum()),
        positive_positions=positives,
        all_positives_confined_to_j10_12=bool(positives) and set(positives).issubset({10, 11, 12}),
        position_counts=counts,
        history_proxy=proxy,
        public_funding_proxies=funding,
        ineligible_fraud_rows=int((y & ~data["eligible"]).sum()),
        interpretation="Historical generator position-label association; invalid control, not causal fraud signal.",
        fits=0,
        inference_rows=0,
    )


def field_map(names):
    candidate = {"amount_minor", "recipient_new", "recipient_new_missing", "device_changed", "device_changed_missing"}
    return [
        dict(
            field=name,
            persisted_in="X",
            available_at="before the candidate decision",
            source="candidate and own recipient/device history"
            if name in candidate
            else "own prior financial journal and pre-decision account capacity",
            limitation="an aggregate, not a complete event prefix",
        )
        for name in names
    ] + [
        dict(
            field="sequence",
            persisted_in="sequence",
            available_at="before the candidate decision",
            source="last 32 prior public events",
            limitation="lossy kind/log amount/log age/account encoding",
        ),
        dict(
            field="truth/scenario/case",
            persisted_in="y/scenario/case",
            available_at="offline evaluation only",
            source="private frozen generator truth",
            limitation="never an online feature",
        ),
        dict(
            field="observed",
            persisted_in="observed",
            available_at="after completion and fixed label horizon",
            source="frozen observed label schedule",
            limitation="not an online feature; -1 means unavailable",
        ),
        dict(
            field="eligible",
            persisted_in="eligible",
            available_at="before antifraud decision",
            source="frozen monetary executor capacity and operation fee",
            limitation="financing refusal is not detector success",
        ),
        dict(
            field="response/delay",
            persisted_in="response/delay",
            available_at="after intervention, evaluation only",
            source="frozen response schedule",
            limitation="not online features or evidence of true fraud",
        ),
        dict(
            field="owner/instruction",
            persisted_in="owner/instruction",
            available_at="identity and pairing only",
            source="frozen generator identifiers",
            limitation="not model inputs or fraud proxies",
        ),
        dict(
            field="score",
            persisted_in="new diagnostic score vectors",
            available_at="pre-decision model inference",
            source="unchanged native M3-0 on archived X",
            limitation="risk estimate, not private fraud truth",
        ),
        dict(
            field="urgent/no_shift/funding_type",
            persisted_in="reconstructed private categories",
            available_at="offline reconstruction only",
            source="archived private RNG, primary and S2 only",
            limitation="source of funding events is public; private assignment/intention is not",
        ),
        dict(
            field="full_prefix",
            persisted_in="case examples only",
            available_at="before selected example decision",
            source="deterministic frozen monetary execution",
            limitation="only 12 existing primary/S2 groups replayed",
        ),
    ]


def run(archive, output, package_protocol):
    """One approved diagnostic pass; no training, reselection or fresh worlds."""
    started = time.monotonic()
    archive, output, package_protocol = (
        Path(archive).resolve(),
        Path(output).resolve(),
        Path(package_protocol).resolve(),
    )
    if output.is_relative_to(archive) or archive.is_relative_to(output):
        raise ValueError("output_overlaps_archive")
    package = read(package_protocol)
    scope = package["nr02"]
    required = dict(
        selected=SELECTED,
        audit_groups=30,
        reconstruction_stresses=["primary", "S2"],
        reconstruction_groups=12,
        maximum_case_examples=60,
    )
    if any(scope.get(key) != expected for key, expected in required.items()):
        raise ValueError("unapproved_nr02_scope")
    expected_hashes = dict(
        (name, ARCHIVE_ANCHORS[name]) for name in ("registration.json", "results.json", "selection.json")
    )
    expected_hashes["native-deployment/model.ubj"] = "49985548e9ac6a2cf98efe26316cd586cc7569c38dfe80bdd5625de5598255ae"
    if scope.get("archive_hashes") != expected_hashes:
        raise ValueError("unapproved_archive_hashes")
    if output.exists() and any(output.iterdir()):
        raise ValueError("output_not_empty")
    output.mkdir(parents=True, exist_ok=True)
    bound = verify_archive(archive)
    protocol = bound["protocol"]
    if protocol["rows_per_group"] != 60000 or protocol["seeds"]["audit"] != [93001, 93002, 93003]:
        raise ValueError("unapproved_archive_world")
    if Path(sys.executable).resolve() != Path(protocol["executable"]).resolve() or sys.version != protocol["python"]:
        raise ValueError("frozen_interpreter_mismatch")
    import xgboost as xgb

    if xgb.__version__ != protocol["versions"]["xgboost"] or np.__version__ != protocol["versions"]["numpy"]:
        raise ValueError("frozen_library_version_mismatch")
    model = xgb.Booster()
    model.load_model(archive / "native-deployment/model.ubj")
    model.set_param({"nthread": 1})
    if model.num_features() != 27:
        raise ValueError("native_feature_count_mismatch")
    names = bound["descriptor"]["feature_names"]
    summary, examples = {}, []
    score_seconds, reconstruction_seconds = 0.0, 0.0
    scored_rows = 0
    provenance = dict(
        archive=str(archive),
        package_protocol_sha256=digest(package_protocol),
        source_hashes=bound["registration"]["sources"],
        before_hashes=bound["hashes"],
        model_format="xgboost_ubj",
        model_sha256=expected_hashes["native-deployment/model.ubj"],
        artifact_policy=POLICY,
        original_audit_scores_persisted=False,
        recorded_tuning_reload_parity=bound["descriptor"]["reload_parity"],
    )
    write(output / "provenance-before.json", provenance)
    historical_null = {}
    for path in sorted((archive / "data/null").glob("*.npz")):
        data, metadata = load_arrays(path), read(path.with_suffix(".json"))
        validate_group(data, metadata, names)
        historical_null[path.stem] = null_position_summary(data, names)
    write(output / "historical-null-position.json", historical_null)
    print(json.dumps(dict(stage="historical_null_saved_only", groups=2, fits=0, inference_rows=0)), flush=True)
    with frozen_modules(archive / "source-snapshot", bound["registration"]["sources"]) as (world, metrics, projector):
        if tuple(names) != projector.FEATURE_NAMES:
            raise ValueError("frozen_feature_order_mismatch")
        for path in bound["paths"]:
            if time.monotonic() - started > 2400:
                raise ValueError("nr02_compute_budget_exceeded")
            stage = time.monotonic()
            data, metadata = load_arrays(path), read(path.with_suffix(".json"))
            validate_group(data, metadata, names)
            family = int(path.stem.split("-")[0])
            _, prevalence, stress = path.stem.split("-")
            if (
                metadata["seed"] != protocol["seeds"]["audit"][family]
                or metadata["instructions"] != 60000
                or metadata["prevalence"] != float(prevalence)
                or metadata["stress"] != stress
                or metadata["owners"] != 3000
                or metadata["fraud_cases"] != (200 if float(prevalence) == 0.01 else 1000)
                or not all(str(value).startswith(str(metadata["seed"]) + "-") for value in data["instruction"])
            ):
                raise ValueError("group_frozen_configuration_mismatch")
            scores = model.predict(xgb.DMatrix(data["X"], missing=np.nan, nthread=1))
            scored_rows += len(scores)
            expected = load_arrays(archive / "predictions" / path.name)
            action, measured = verify_decisions(
                data,
                scores,
                expected[SELECTED],
                metrics,
                bound["results"]["groups"][SELECTED][path.stem],
                POLICY,
                require_quality=metadata["stress"] in protocol["stress_quality_required"],
            )
            comparator = metrics.actions(data, bound["selection"]["rules_comparator"]["config"])
            if not np.array_equal(comparator, expected["rules"]):
                raise ValueError("rules_comparator_parity_failed")
            group = diagnose_group(
                data, scores, action, metrics.rule_mask(data, POLICY["strength"]), POLICY["threshold"]
            )
            group.update(
                metadata={key: metadata[key] for key in ("seed", "prevalence", "stress", "instructions", "owners")},
                parity=dict(action=True, counts=True),
                measured=measured,
                field_coverage=feature_coverage(data, names),
                rules_comparator=dict(
                    fraud_detected=int((data["y"].astype(bool) & (comparator > 0)).sum()),
                    paired_gained=int((data["y"].astype(bool) & (action > 0) & (comparator == 0)).sum()),
                    paired_lost=int((data["y"].astype(bool) & (action == 0) & (comparator > 0)).sum()),
                ),
            )
            score_seconds += time.monotonic() - stage
            if score_seconds > 600:
                raise ValueError("nr02_scoring_budget_exceeded")
            print(json.dumps(dict(stage="scoring_parity", group=path.stem, rows=len(scores), parity=True)), flush=True)
            if metadata["stress"] in scope["reconstruction_stresses"]:
                stage = time.monotonic()
                reconstruction, sampled = reconstruct_group(world, data, metadata, scores, action, path.stem)
                reconstruction_seconds += time.monotonic() - stage
                if reconstruction_seconds > 1800 or len(examples) + len(sampled) > 60:
                    raise ValueError("nr02_reconstruction_budget_exceeded")
                group["reconstruction"] = reconstruction
                examples.extend(sampled)
                print(
                    json.dumps(
                        dict(stage="frozen_reconstruction", group=path.stem, array_parity=True, examples=len(sampled))
                    ),
                    flush=True,
                )
            else:
                group["reconstruction"] = dict(
                    status="not_authorized_for_this_stress", private_categories_available=False
                )
            target = output / "scores" / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                np.savez_compressed(stream, score=scores, instruction=data["instruction"], owner=data["owner"])
            group["scores"] = dict(path=str(target.relative_to(output)), sha256=digest(target), dtype=str(scores.dtype))
            write(output / "groups" / (path.stem + ".json"), group)
            summary[path.stem] = group
    reconstructed_groups = sum(group["reconstruction"].get("array_parity", False) for group in summary.values())
    if time.monotonic() - started > 2400:
        raise ValueError("nr02_compute_budget_exceeded")
    if scored_rows != 1800000 or len(summary) != 30 or reconstructed_groups != 12:
        raise ValueError("nr02_executed_coverage_mismatch")
    after = {name: digest(inside(archive, name)) for name in bound["hashes"]}
    if after != bound["hashes"]:
        raise ValueError("historical_artifacts_changed")
    fields = field_map(names)
    write(output / "field-availability.json", fields)
    write(
        output / "case-examples.json",
        dict(
            selection="one owner per five category buckets per replayed group, SHA256 NR02|group|owner",
            private_evaluation_only=True,
            examples=examples,
        ),
    )
    write(
        output / "summary.json",
        dict(
            status="complete_diagnostic_pass",
            fits=0,
            models_scored=[SELECTED],
            scored_rows=scored_rows,
            scored_groups=30,
            reconstructed_groups=12,
            case_examples=len(examples),
            final_opened=False,
            selection_changed=False,
            historical_hashes_unchanged=True,
            after_hashes=after,
            elapsed_seconds=time.monotonic() - started,
            scoring_seconds=score_seconds,
            reconstruction_seconds=reconstruction_seconds,
            groups=summary,
            limitations=[
                "Viewed synthetic audit only; no new holdout or quality claim.",
                "Invalid positional null does not establish causal fraud signal.",
                "Historical audit score bit parity is unavailable; all actions and counts matched.",
                "Private categories/full prefix reconstructed only for primary/S2.",
                "Financing refusals remain fraud misses; cases/owners, not independent attempts.",
            ],
        ),
    )
    with (output / "groups.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=[
                "group",
                "fraud_rows",
                "fraud_misses",
                "ineligible_misses",
                "first_detected_cases",
                "later_only_cases",
                "wholly_missed_cases",
            ],
        )
        writer.writeheader()
        for name, group in summary.items():
            writer.writerow(
                dict(
                    group=name,
                    fraud_rows=group["cohorts"]["fraud"]["rows"],
                    fraud_misses=group["fraud_misses"]["total"],
                    ineligible_misses=group["fraud_misses"]["financing_ineligible"],
                    first_detected_cases=group["cases"]["first_detected"],
                    later_only_cases=group["cases"]["later_only_detected"],
                    wholly_missed_cases=group["cases"]["wholly_missed"],
                )
            )
    manifest = {
        str(path.relative_to(output)).replace("\\", "/"): digest(path)
        for path in sorted(output.rglob("*"))
        if path.is_file()
    }
    write(
        output / "manifest.json",
        dict(files=manifest, historical_hashes_unchanged=True, package_protocol_sha256=digest(package_protocol)),
    )
    print(json.dumps(dict(status="complete_diagnostic_pass", groups=30, reconstruction=12, fits=0)), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--protocol", required=True, type=Path)
    args = parser.parse_args()
    try:
        run(args.archive, args.output, args.protocol)
    except Exception as error:
        print(json.dumps(dict(status="stopped", error=type(error).__name__, detail=str(error))), flush=True)
        raise


def verify_array_parity(saved, reconstructed):
    """Stop on a change to any frozen array, including missing-value masks."""
    if set(saved) != set(reconstructed):
        raise ValueError("reconstruction_schema_mismatch")
    for name, before in saved.items():
        after = reconstructed[name]
        if before.shape != after.shape or before.dtype != after.dtype:
            raise ValueError("reconstruction_array_mismatch:" + name)
        floating = before.dtype.kind in "fc"
        if not np.array_equal(before, after, equal_nan=floating):
            raise ValueError("reconstruction_array_mismatch:" + name)
    return True


def score_summary(scores, threshold):
    values = np.asarray(scores)
    if not len(values):
        return {"rows": 0, "min": None, "median": None, "max": None, "margin_median": None}
    return dict(
        rows=len(values),
        min=float(values.min()),
        median=float(np.median(values)),
        max=float(values.max()),
        margin_median=float(np.median(values - threshold)),
    )


def diagnose_group(data, scores, action, rule_fired, threshold):
    """Describe fixed-policy decisions; private labels are evaluation-only."""
    scores, action, rule_fired = np.asarray(scores), np.asarray(action), np.asarray(rule_fired, dtype=bool)
    y, eligible = data["y"].astype(bool), data["eligible"].astype(bool)
    if any(len(v) != len(y) for v in (scores, action, rule_fired)):
        raise ValueError("diagnostic_length_mismatch")
    if not np.isfinite(scores).all() or np.any((scores < 0) | (scores > 1)):
        raise ValueError("invalid_probability_scores")
    flagged, ml = action > 0, scores >= threshold
    expected = (rule_fired | ml) & eligible
    if not np.array_equal(flagged, expected):
        raise ValueError("fixed_policy_action_mismatch")
    missed = y & ~flagged
    first = np.zeros(len(y), dtype=bool)
    positions = np.flatnonzero(y)
    if len(positions):
        first[positions[np.unique(data["case"][y], return_index=True)[1]]] = True
    cases = np.unique(data["case"][y])
    detected = np.unique(data["case"][y & flagged])
    first_detected = int((first & flagged).sum())
    masks = dict(
        fraud=y,
        app=data["scenario"] == 1,
        ato=data["scenario"] == 2,
        first_fraud_payment=first,
        later_fraud_payment=y & ~first,
        eligible_fraud=y & eligible,
        ineligible_fraud=y & ~eligible,
        missed_fraud=missed,
        lawful_eligible=~y & eligible,
        lawful_ineligible=~y & ~eligible,
        missing_observed_label=data["observed"] == -1,
    )
    cohorts = {}
    for label, mask in masks.items():
        count = int(mask.sum())
        fraud_count = int((mask & y).sum())
        cohorts[label] = dict(
            rows=count,
            owners=len(np.unique(data["owner"][mask])),
            fraud_cases=len(np.unique(data["case"][mask & y])),
            detected=int((mask & flagged).sum()),
            recall=float((mask & y & flagged).sum() / fraud_count) if fraud_count else None,
            scores=score_summary(scores[mask], threshold),
        )
    return dict(
        cohorts=cohorts,
        fraud_misses=dict(
            total=int(missed.sum()),
            financing_ineligible=int((missed & ~eligible).sum()),
            ineligible_score_at_or_above_threshold=int((missed & ~eligible & ml).sum()),
            eligible_below_threshold_without_rule=int((missed & eligible & ~ml & ~rule_fired).sum()),
        ),
        cases=dict(
            total=len(cases),
            first_detected=first_detected,
            any_detected=len(detected),
            later_only_detected=len(detected) - first_detected,
            wholly_missed=len(cases) - len(detected),
        ),
        triggers=dict(
            eligible_rule_only=int((eligible & rule_fired & ~ml).sum()),
            eligible_ml_only=int((eligible & ml & ~rule_fired).sum()),
            eligible_both=int((eligible & ml & rule_fired).sum()),
            suppressed_by_financing=int((~eligible & (ml | rule_fired)).sum()),
        ),
    )


if __name__ == "__main__":
    main()
