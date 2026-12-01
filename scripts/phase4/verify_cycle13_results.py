"""Independently recount cycle13 outcomes and verify paired stored evidence."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

if not __debug__:
    raise RuntimeError("Run the verifier without Python optimization; assertions are required")

ROOT = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--run", type=Path, required=True)
OUT = parser.parse_args().run.resolve()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_groups(bundle, scores, choice, expected):
    assert np.isfinite(scores).all(), "Non-finite saved scores"
    predicted = scores >= choice["threshold"] if choice["feasible"] else np.zeros(len(scores), dtype=bool)
    truth = bundle["truth"].astype(bool)
    summary = []
    for group in np.unique(bundle["groups"]):
        m = bundle["groups"] == group
        y, z = truth[m], predicted[m]
        tp, fp = int((y & z).sum()), int((~y & z).sum())
        fn, tn = int((y & ~z).sum()), int((~y & ~z).sum())
        row = expected[str(group)]
        assert row["confusion_matrix"] == [[tn, fp], [fn, tp]], group
        passed = bool(tp + fp > 0 and 5 * tp >= 3 * (tp + fn) and 200 * fp <= fp + tn and tp >= fp)
        assert row["passed"] == passed, group
        for key, actual in [
            ("recall", tp / (tp + fn)),
            ("false_positive_rate", fp / (fp + tn)),
            ("precision", tp / (tp + fp) if tp + fp else 0),
        ]:
            assert abs(row[key] - actual) < 1e-12, (group, key)
        summary.append(
            {"group": str(group), "passed": passed, "recall": tp / (tp + fn), "tp": tp, "fp": fp, "fn": fn, "tn": tn}
        )
    return summary


registered = read(OUT / "registration.json")
protocol = read(ROOT / "configs/phase4/lab-quality-cycle13.json")
selection = read(OUT / "selection.json")
assert sha(ROOT / "configs/phase4/lab-quality-cycle13.json") == registered["protocol_sha256"]
for name, expected in registered["source_sha256"].items():
    assert sha(ROOT / name) == expected
    assert sha(OUT / "source-snapshot" / name) == expected
parent = Path(registered["cycle7_path"])
matrices = rows = 0
for world in protocol["worlds"]:
    old = read(parent / "worlds" / world / "datasets.json")
    new = read(OUT / "worlds" / world / "datasets.json")
    for a, b in zip(old, new, strict=True):
        old_path, new_path = parent / "worlds" / world / a["matrix"], OUT / "worlds" / world / b["matrix"]
        assert sha(old_path) == a["matrix_sha256"] == b["source85_sha256"]
        assert sha(new_path) == b["matrix_sha256"]
        with np.load(old_path, allow_pickle=False) as x, np.load(new_path, allow_pickle=False) as y:
            assert np.array_equal(x["X"], y["X"][:, :85], equal_nan=True)
            for key in ["observed_labels", "is_fraud", "part", "event_ids", "case_ids"]:
                assert np.array_equal(x[key], y[key]), (world, key)
            assert np.isfinite(y["X"][:, 85:]).all()
            rows += len(x["X"])
            matrices += 1
required = protocol["worlds"][:6]
summary, manifests = {}, {}
for entry in protocol["candidates"]:
    name = entry["name"]
    d = OUT / "candidates" / name
    manifest = read(d / "manifest.json")
    manifests[name] = manifest
    assert sha(d / "manifest.json") == selection["candidates"][name]["manifest_sha256"]
    assert sha(d / "pipeline.joblib") == manifest["pipeline_sha256"]
    assert sha(d / "validation-controls.npz") == manifest["controls_sha256"]
    assert sha(d / "fresh-reload.json") == selection["candidates"][name]["fresh_reload_sha256"]
    reload = read(d / "fresh-reload.json")
    assert reload["verified"] and set(reload["parity"]) == set(protocol["worlds"])
    assert all(row["max_abs_error"] == 0 for row in reload["parity"].values())
    checked = {}
    with np.load(d / "validation-controls.npz", allow_pickle=False) as bundle:
        for world in protocol["worlds"]:
            common = {field: bundle[f"{world}_{field}"] for field in ["truth", "groups"]}
            checked[world] = check_groups(
                common, bundle[f"{world}_scores"], manifest["selection"], manifest["evaluation"][world]["by_group"]
            )
    groups = [g for w in required for g in checked[w]]
    assert manifest["globally_eligible"] == all(g["passed"] for g in groups)
    summary[name] = {
        "required_passed": sum(g["passed"] for g in groups),
        "required_total": len(groups),
        "nominal_min_recall": min(g["recall"] for g in checked["nominal"]),
        "required_min_recall": min(g["recall"] for g in groups),
        "threshold": manifest["selection"]["threshold"],
    }
sensitivity = read(OUT / "sensitivity.json")
cell_summary = {}
for cell in protocol["sensitivity"]["cells"]:
    checks = {name: [] for name in manifests}
    for world in required:
        path = OUT / "sensitivity" / f"{cell['name']}--{world}.npz"
        report = sensitivity["evaluations"][cell["name"]][world]
        assert sha(path) == report["scores_sha256"]
        with np.load(path, allow_pickle=False) as bundle:
            with np.load(
                OUT / "candidates" / protocol["primary_candidate"] / "validation-controls.npz", allow_pickle=False
            ) as original:
                for field in ("labels", "truth", "groups", "event_ids", "case_ids"):
                    assert np.array_equal(bundle[field], original[f"{world}_{field}"]), (cell["name"], world, field)
            for name, manifest in manifests.items():
                checks[name].extend(
                    check_groups(
                        bundle, bundle[name + "_scores"], manifest["selection"], report["candidates"][name]["by_group"]
                    )
                )
    cell_summary[cell["name"]] = {
        name: {"passed": sum(g["passed"] for g in groups), "minimum_recall": min(g["recall"] for g in groups)}
        for name, groups in checks.items()
    }
primary = protocol["primary_candidate"]
primary_passed = summary[primary]["required_passed"] == summary[primary]["required_total"]
assert selection["primary_candidate"] == primary
assert selection["scientifically_eligible"] == primary_passed
assert selection["selected"] == (primary if primary_passed else None)
assert selection["threshold"] == (summary[primary]["threshold"] if primary_passed else None)
working_pass = all(
    cell_summary[cell["name"]][primary]["passed"] == 32
    for cell in protocol["sensitivity"]["cells"]
    if cell["role"] == "working"
)
assert sensitivity["all_working_cells_passed"] == working_pass
assert sensitivity["final_gate_passed"] == (working_pass and selection["selected"] == primary)
supervision = read(OUT / "supervision-summary.json")
assert supervision["status"] == "complete" and supervision["all_resources_succeeded"]
assert supervision["fit_attempts_consumed"] == 3
for report in supervision["reports"]:
    assert report == read(OUT / f"resources-{report['stage']}.json")
    assert report["status"] == "succeeded" and report["returncode"] == 0
    assert report["limit_exceeded"] is None and report["monitor_error"] is None
result = {
    "verified": True,
    "matrix_count": matrices,
    "matrix_rows": rows,
    "source_snapshot_files": len(registered["source_sha256"]),
    "candidates": summary,
    "sensitivity_cells": cell_summary,
    "independent_group_checks": 150 + len(cell_summary) * 32 * 3,
    "final_gate_passed": sensitivity["final_gate_passed"],
}
(OUT / "independent-verification.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps({key: value for key, value in result.items() if key != "sensitivity_cells"}, indent=2))
