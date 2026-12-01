"""Small software fixtures; no research datasets or classifier fits."""

import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import numpy as np

from safeflow.experiment import digest, write_json
from scripts.phase4 import lab_quality_cycle14_fit as fit


class EvidenceTests(unittest.TestCase):
    def test_all_eligible_models_get_15_cells_32_groups_with_frozen_sequence(self):
        class FixtureModel:
            def __init__(self, sequence):
                self.sequence = sequence

            def predict_proba(self, matrix):
                if self.sequence:
                    np.testing.assert_array_equal(matrix[:, 97:], np.full((3, 8), 7.0))
                scores = matrix[:, 0] if self.sequence else np.zeros(len(matrix))
                return np.column_stack([1 - scores, scores])

        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp)
            worlds = ["nominal", "w1", "w2", "w3", "w4", "single_use_recipients"]
            names = ["a", "sequence_xgb"]
            cells = [
                {"name": "cell" + str(i), "role": "working" if i < 12 else "negative_control", "overrides": {}}
                for i in range(15)
            ]
            protocol = {
                "selection_order": names,
                "required_worlds": worlds,
                "sensitivity_cells": cells,
                "instruction_world": {},
            }
            record = {"protocol_sha256": "p", "parent": str(root / "parent")}
            rows_by_world, loaded = {}, {}
            for world in worlds:
                rows, crows, common = [], [], {k: [] for k in ("labels", "truth", "groups", "event_ids", "case_ids")}
                for index in range(2 if world == "single_use_recipients" else 6):
                    ds = "d" + str(index)
                    base = np.zeros((3, 97))
                    base[:, 0] = [0.9, 0.1, 0.2]
                    values = {
                        "X": base,
                        "part": np.repeat("stress" if world == "single_use_recipients" else "validation", 3),
                        "observed_labels": np.array([1, 0, 0]),
                        "is_fraud": np.array([1, 0, 0]),
                        "event_ids": np.array([ds + str(i) for i in range(3)]),
                        "case_ids": np.array([ds + str(i) for i in range(3)]),
                    }
                    for arm, matrix in (("parent", base), ("C", np.column_stack([base, np.full((3, 8), 7.0)]))):
                        path = root / arm / "worlds" / world / (ds + ".npz")
                        path.parent.mkdir(parents=True, exist_ok=True)
                        np.savez_compressed(path, **{**values, "X": matrix})
                        row = {"dataset_id": ds, "matrix": ds + ".npz", "matrix_sha256": digest(path)}
                        (rows if arm == "parent" else crows).append(row)
                    source = root / (world + ds + "-85.npz")
                    np.savez_compressed(source, X=base[:, :85], event_ids=values["event_ids"])
                    loaded[(world, ds)] = {
                        "source85": source,
                        "events": [1, 2, 3],
                        "case_ids": {},
                        "plans": [],
                        "world": {},
                    }
                    for key, src in (
                        ("labels", "observed_labels"),
                        ("truth", "is_fraud"),
                        ("event_ids", "event_ids"),
                        ("case_ids", "case_ids"),
                    ):
                        common[key].append(values[src])
                    common["groups"].append(np.repeat(ds, 3))
                rows_by_world[world] = rows
                write_json(root / "C/worlds" / world / "datasets.json", crows)
                for name in names:
                    directory = root / "candidates" / name
                    directory.mkdir(parents=True, exist_ok=True)
                    path = directory / "validation-controls.npz"
                    previous = dict(np.load(path, allow_pickle=False)) if path.exists() else {}
                    np.savez_compressed(
                        path, **previous, **{world + "_" + key: np.concatenate(parts) for key, parts in common.items()}
                    )
                    write_json(directory / "manifest.json", {})
            stack.enter_context(patch.object(fit, "verify_fit", return_value=(record, protocol, {})))
            stack.enter_context(
                patch.object(fit, "select", return_value={"candidates": {n: {"eligible": True} for n in names}})
            )
            stack.enter_context(
                patch.object(fit, "checked_manifest", return_value={"selection": {"feasible": True, "threshold": 0.8}})
            )
            stack.enter_context(
                patch.object(fit, "parent_rows", side_effect=lambda record, world: rows_by_world[world])
            )
            stack.enter_context(
                patch.object(
                    fit, "public_inputs", side_effect=lambda record, world, row: loaded[(world, row["dataset_id"])]
                )
            )
            stack.enter_context(patch.object(fit, "make_instruction_world", return_value=([], {})))
            stack.enter_context(patch.object(fit, "project_instruction_observations", return_value=np.zeros((3, 12))))
            stack.enter_context(
                patch.object(
                    fit.joblib, "load", side_effect=lambda path: FixtureModel(path.parent.name == "sequence_xgb")
                )
            )
            stack.enter_context(patch("builtins.print"))
            result = fit.run_sensitivity(root)
            self.assertEqual(result["sensitivity_selected"], "sequence_xgb")
            self.assertFalse(result["candidates"]["a"]["all_working_cells_passed"])
            self.assertEqual(len(list((root / "sensitivity").glob("*.npz"))), 90)

    def test_manifest_rejects_cross_registration_role_and_stale_reload(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = root / "candidates/a"
            directory.mkdir(parents=True)
            write_json(root / "registration.json", {"x": 1})
            write_json(root / "fit-preregistration.json", {"versions": {"v": "1"}})
            write_json(directory / "state.json", {"status": "complete"})
            (directory / "pipeline.joblib").write_bytes(b"fixture")
            (directory / "validation-controls.npz").write_bytes(b"fixture")
            record = {"protocol_sha256": "p", "feature_names": ["f"]}
            protocol = {"candidates": {"a": {"role": "candidate", "hypothesis": "A"}}}
            manifest = {
                "candidate_id": "a",
                "role": "candidate",
                "hypothesis": "A",
                "protocol_sha256": "p",
                "feature_names": ["f"],
                "versions": {"v": "1"},
                "registration_sha256": digest(root / "registration.json"),
                "fit_preregistration_sha256": digest(root / "fit-preregistration.json"),
                "pipeline_sha256": digest(directory / "pipeline.joblib"),
                "controls_sha256": digest(directory / "validation-controls.npz"),
            }
            write_json(directory / "manifest.json", manifest)
            write_json(
                directory / "fresh-reload.json",
                {"verified": True, "manifest_sha256": digest(directory / "manifest.json")},
            )
            self.assertEqual(fit.checked_manifest(root, "a", record, protocol, fresh=True), manifest)
            for key, value in (("role", "pilot"), ("protocol_sha256", "other"), ("registration_sha256", "old")):
                write_json(directory / "manifest.json", {**manifest, key: value})
                with self.assertRaisesRegex(ValueError, "provenance"):
                    fit.checked_manifest(root, "a", record, protocol)
            write_json(directory / "manifest.json", {**manifest, "metadata": {"changed": True}})
            with self.assertRaisesRegex(ValueError, "freshly"):
                fit.checked_manifest(root, "a", record, protocol, fresh=True)

    def test_gate_claims_recomputed_from_frozen_scores(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            values = {
                "scores": np.array([0.9, 0.1, 0.2]),
                "labels": np.array([1, 0, 0]),
                "truth": np.array([1, 0, 0]),
                "groups": np.array(["g"] * 3),
                "event_ids": np.array(["1", "2", "3"]),
                "case_ids": np.array(["a", "b", "c"]),
            }
            choice = fit.choose_grouped_operating_point(
                values["labels"].tolist(),
                values["scores"].tolist(),
                values["groups"].tolist(),
                max_fpr=0.005,
                min_precision=0.5,
            )
            np.savez_compressed(root / "validation-controls.npz", **{"nominal_" + k: v for k, v in values.items()})
            manifest = {
                "controls_sha256": digest(root / "validation-controls.npz"),
                "selection": choice,
                "evaluation": {"nominal": fit._evaluate(choice, values)},
            }
            fit.checked_evaluation(root, manifest, {"worlds": ["nominal"]})
            manifest["evaluation"]["nominal"]["by_group"]["g"]["recall"] = 0.0
            with self.assertRaisesRegex(ValueError, "gate differs"):
                fit.checked_evaluation(root, manifest, {"worlds": ["nominal"]})

    def test_control_rejects_changed_matrix_before_inference(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "worlds/nominal"
            root.mkdir(parents=True)
            (root / "x.npz").write_bytes(b"changed")
            write_json(root / "datasets.json", [{"matrix": "x.npz", "matrix_sha256": "old"}])
            with self.assertRaisesRegex(ValueError, "matrix changed"):
                fit.control(temp, {"parent": temp}, "linear_pauc", "nominal", None)

    def test_sensitivity_preserves_payment_base_and_frozen_sequence(self):
        parent = np.arange(194, dtype=float).reshape(2, 97)
        extra = np.ones((2, 12))
        sequence = np.full((2, 8), 7.0)
        matrix = fit.sensitivity_matrix(parent, extra, sequence)
        np.testing.assert_array_equal(matrix[:, :85], parent[:, :85])
        np.testing.assert_array_equal(matrix[:, 85:97], extra)
        np.testing.assert_array_equal(matrix[:, 97:], sequence)
        with self.assertRaises(ValueError):
            fit.sensitivity_matrix(parent, extra[:, :11])

    def test_all_working_cells_required_diagnostics_do_not_select(self):
        cells = [{"name": "work", "role": "working"}, {"name": "null", "role": "negative_control"}]
        evaluations = {
            "work": {"w": {"candidates": {"a": {"all_groups_passed": False}}}},
            "null": {"w": {"candidates": {"a": {"all_groups_passed": True}}}},
        }
        self.assertFalse(fit.sensitivity_passes("a", cells, ["w"], evaluations))
        evaluations["work"]["w"]["candidates"]["a"]["all_groups_passed"] = True
        evaluations["null"]["w"]["candidates"]["a"]["all_groups_passed"] = False
        self.assertTrue(fit.sensitivity_passes("a", cells, ["w"], evaluations))

    def test_no_eligible_candidate_requires_no_model_or_public_data(self):
        with tempfile.TemporaryDirectory() as temp:
            protocol = {"selection_order": ["a"]}
            with (
                patch.object(fit, "verify_fit", return_value=({"protocol_sha256": "p"}, protocol, {})),
                patch.object(fit, "select", return_value={"candidates": {"a": {"eligible": False}}}),
                patch.object(fit.joblib, "load", side_effect=AssertionError("model access")),
            ):
                result = fit.run_sensitivity(temp)
            self.assertEqual(result["status"], "not_required_no_full32_candidate")
            self.assertFalse(result["final_generation_authorized"])


if __name__ == "__main__":
    unittest.main()
