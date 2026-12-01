import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts.phase4.bank_feasibility_frontier import analyze_family, run


def group(scores, truth, *, eligible=None, owners=None, response=None, frozen=None):
    n = len(scores)
    return {
        "score": np.array(scores, dtype=np.float32),
        "y": np.array(truth, dtype=bool),
        "scenario": np.array([2 if value else 0 for value in truth], dtype=np.int8),
        "eligible": np.array(eligible if eligible is not None else [True] * n, dtype=bool),
        "owner": np.array(owners if owners is not None else list(range(n)), dtype=np.int32),
        "response": np.array(response if response is not None else [0] * n, dtype=np.int8),
        "case": np.array([i if value else -1 for i, value in enumerate(truth)], dtype=np.int32),
        "action": np.array(frozen if frozen is not None else [0] * n, dtype=np.int8),
    }


def four(data):
    return {name: {key: value.copy() for key, value in data.items()} for name in ("p1", "p5", "s2p1", "s2p5")}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def bundle(root, *, bad_last_action=False, bad_descriptor=False):
    tuning = root / "tuning"
    tuning.mkdir(parents=True)
    data = group([0.9, 0.8, 0.8, 0.1], [1, 1, 0, 0])
    groups = []
    files = {}
    for family in range(3):
        for stress in ("primary", "S2"):
            for prevalence in (0.01, 0.05):
                filename = f"{family}-{stress}-{prevalence:g}.npz"
                columns = {key: value for key, value in data.items() if key not in ("score", "action")}
                columns.update(score_A=data["score"], score_B=data["score"], action_A=data["action"])
                columns["action_B"] = data["action"].copy()
                if bad_last_action and family == 2 and stress == "S2" and prevalence == 0.05:
                    columns["action_B"][0] = 1
                # This unused object column must never be read, even from a trusted fixture.
                columns["unused"] = np.array([{"not": "an input"}], dtype=object)
                np.savez_compressed(tuning / filename, **columns)
                files[filename] = digest(tuning / filename)
                groups.append({"family": family, "stress": stress, "prevalence": prevalence, "arrays": filename})
    if bad_descriptor:
        groups[-1]["arrays"] = "../audit/2-S2-0.05.npz"
    models = {
        f"{representation}-{family}": {"config": {"mode": "ml", "reaction": "verify", "threshold": 1.000001}}
        for family in range(3)
        for representation in ("A", "B")
    }
    write_json(tuning / "groups.json", {"groups": groups})
    write_json(tuning / "selection.json", {"selected": "B", "models": models})
    files.update({name: digest(tuning / name) for name in ("groups.json", "selection.json")})
    write_json(tuning / "manifest.json", {"files": files})
    protocol = {
        "version": "event-world.v2-cycle1-r1a",
        "rows_per_group": 4,
        "prevalence": [0.01, 0.05],
        "tuning_stress": ["primary", "S2"],
        "representations": {"A": "X", "B": "X_prefix179"},
        "fit_schedule": ["A-0", "B-0", "A-1", "B-1", "A-2", "B-2"],
        "policies": {"model": {"mode": "ml", "reaction": "verify"}},
        "gates": {
            "ato_recall": 0.5,
            "false_intervention_per1000": 10,
            "hard_per1000": 1,
            "affected_owners_per1000": 50,
            "min_cases": 150,
            "min_app_cases": 50,
            "min_ato_cases": 50,
        },
    }
    write_json(root / "protocol.json", protocol)
    return {
        name: digest(root / name)
        for name in ("protocol.json", "tuning/manifest.json", "tuning/groups.json", "tuning/selection.json")
    }


class FrontierTests(unittest.TestCase):
    def test_equal_scores_are_indivisible_before_constraint_evaluation(self):
        data = group([0.9, 0.8, 0.8, 0.1], [1, 1, 0, 0], frozen=[1, 0, 0, 0])
        result = analyze_family(four(data), 0.9)
        self.assertEqual(result["candidate_points"], 4)
        self.assertEqual(result["best_feasible"]["groups"]["p1"]["ato_tp"], 1)
        self.assertEqual(result["best_feasible"]["groups"]["p1"]["fp"], 0)
        self.assertEqual(result["first_infeasible"]["groups"]["p1"]["ato_tp"], 2)
        self.assertEqual(result["first_infeasible"]["groups"]["p1"]["fp"], 1)
        self.assertTrue(result["best_feasible"]["joint_ato_50"])

    def test_ineligible_fraud_stays_in_denominator_but_never_intervenes(self):
        data = group([1.0, 0.9, 0.2], [1, 1, 0], eligible=[False, True, True], frozen=[0, 1, 0])
        result = analyze_family(four(data), 0.9)
        self.assertEqual(result["candidate_points"], 3)
        self.assertEqual(result["support"]["p1"]["ato_rows"], 2)
        self.assertEqual(result["best_feasible"]["groups"]["p1"]["ato_recall"], 0.5)

    def test_repeated_lawful_owner_is_affected_only_once(self):
        data = group(
            [0.9, 0.8, 0.8] + [0.1] * 998,
            [1] + [0] * 1000,
            owners=[1001, 0, 0] + list(range(1, 999)),
        )
        result = analyze_family(four(data), 1.000001)
        point = result["best_feasible"]["groups"]["p1"]
        self.assertEqual(point["fp"], 2)
        self.assertEqual(point["affected_owners"], 1)

    def test_response_two_is_hard_and_one_per_thousand_is_allowed(self):
        data = group(
            [0.9, 0.8, 0.7] + [0.1] * 998,
            [1] + [0] * 1000,
            response=[2, 2, 2] + [0] * 998,
        )
        result = analyze_family(four(data), 1.000001)
        self.assertEqual(result["best_feasible"]["groups"]["p1"]["hard"], 1)
        self.assertEqual(result["best_feasible"]["groups"]["p1"]["hard_per1000"], 1)
        self.assertEqual(result["first_infeasible"]["groups"]["p1"]["hard"], 2)

    def test_ten_false_interventions_per_thousand_is_allowed_eleven_is_not(self):
        data = group([0.9] + [0.8] * 10 + [0.7] + [0.1] * 989, [1] + [0] * 1000)
        result = analyze_family(four(data), 1.000001)
        self.assertEqual(result["best_feasible"]["groups"]["p1"]["fp"], 10)
        self.assertEqual(result["first_infeasible"]["groups"]["p1"]["fp"], 11)

    def test_fifty_affected_owners_per_thousand_is_allowed(self):
        scores = [0.9] + [0.8] * 100 + [0.1] * 900 + [0.7] * 100 + [0.1] * 18900
        owners = [30] + [owner for owner in range(20) for _ in range(1000)]
        data = group(scores, [1] + [0] * 20000, owners=owners)
        result = analyze_family(four(data), 1.000001)
        self.assertEqual(result["best_feasible"]["groups"]["p1"]["affected_owners_per1000"], 50)
        self.assertEqual(result["first_infeasible"]["groups"]["p1"]["affected_owners"], 2)

    def test_frozen_action_parity_preserves_numpy_float32_scalar_comparison(self):
        data = group([0.5, 0.1], [1, 0], frozen=[1, 0])
        threshold = float(np.nextafter(0.5, np.inf))
        result = analyze_family(four(data), threshold)
        self.assertEqual(result["frozen"]["groups"]["p1"]["ato_tp"], 1)
        self.assertTrue(result["frozen_actions_parity"])

    def test_frozen_action_mismatch_is_rejected_before_analysis(self):
        data = group([0.9, 0.1], [1, 0], frozen=[0, 0])
        with self.assertRaisesRegex(ValueError, "frozen_action_mismatch"):
            analyze_family(four(data), 0.9)

    def test_invalid_arrays_and_empty_denominators_fail_closed(self):
        valid = group([0.5, 0.1], [1, 0])
        cases = [
            (group([], []), "empty_group"),
            (group([0.5], [1]), "empty_lawful"),
            (group([0.5], [0]), "empty_ato"),
            (group([np.nan, 0.1], [1, 0]), "invalid_score"),
            (group([1.1, 0.1], [1, 0]), "invalid_score"),
            ({**valid, "owner": np.array([1], np.int32)}, "unaligned"),
            ({**valid, "score": np.array([0.5, 0.1], np.float64)}, "score_dtype"),
            ({**valid, "scenario": np.array([0, 0], np.int8)}, "truth_scenario"),
            ({**valid, "owner": np.array([object(), object()], object)}, "invalid_dtype"),
            ({**valid, "response": np.array([0, 3], np.int8)}, "invalid_response"),
        ]
        for data, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                analyze_family(four(data), 1.000001)

    def test_app_and_ato_support_counts_cases_instead_of_repeated_rows(self):
        data = group([0.9, 0.8, 0.7, 0.1], [1, 1, 1, 0])
        data["scenario"] = np.array([1, 1, 2, 0], np.int8)
        data["case"] = np.array([7, 7, 8, -1], np.int32)
        result = analyze_family(four(data), 1.000001)
        self.assertEqual(result["support"]["p1"]["fraud_cases"], 2)
        self.assertEqual(result["support"]["p1"]["app_cases"], 1)
        self.assertEqual(result["support"]["p1"]["ato_cases"], 1)
        self.assertEqual(result["best_feasible"]["groups"]["p1"]["app_recall"], 1)

    def test_unreachable_ato_has_no_target_point_and_no_alert_precision_is_null(self):
        data = group([1, 0.1], [1, 0], eligible=[False, True])
        result = analyze_family(four(data), 1.000001)
        self.assertIsNone(result["first_joint_ato_50"])
        self.assertIsNone(result["frozen"]["groups"]["p1"]["precision"])
        self.assertIsNone(result["frozen"]["groups"]["p1"]["app_recall"])

    def test_one_common_threshold_cannot_pool_away_a_failing_group(self):
        groups = four(group([0.9, 0.1], [1, 0]))
        groups["p5"] = group([0.2, 0.8], [1, 0])
        result = analyze_family(groups, 1.000001)
        self.assertEqual(result["best_feasible"]["min_ato_recall"], 0)
        self.assertFalse(result["first_joint_ato_50"]["nuisance_passed"])
        self.assertEqual(result["first_joint_ato_50"]["groups"]["p5"]["fp"], 1)


class BundleTests(unittest.TestCase):
    def test_pinned_literal_bundle_writes_all_six_families_without_loading_unused_columns(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            pins = bundle(source)
            before = {path.relative_to(source): digest(path) for path in source.rglob("*") if path.is_file()}
            output = Path(temporary) / "result"
            report = run(source, output, input_pins=pins)
            self.assertEqual(set(report["models"]), {"A-0", "B-0", "A-1", "B-1", "A-2", "B-2"})
            self.assertEqual(report["models"]["B-2"]["best_feasible"]["groups"]["primary/p1"]["ato_tp"], 1)
            self.assertTrue(report["all_frozen_actions_parity"])
            self.assertFalse(report["support_sufficient_all_groups"])
            self.assertEqual(report["fit_count"], 0)
            self.assertEqual(report["predict_count"], 0)
            self.assertEqual(report, json.loads((output / "report.json").read_text(encoding="utf-8")))
            receipt = json.loads((output / "receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["report_sha256"], digest(output / "report.json"))
            self.assertEqual(receipt["input_sha256"], report["input_sha256"])
            after = {path.relative_to(source): digest(path) for path in source.rglob("*") if path.is_file()}
            self.assertEqual(before, after)

    def test_hash_mismatch_rejects_bundle_without_an_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            pins = bundle(source)
            with (source / "tuning" / "2-S2-0.05.npz").open("ab") as stream:
                stream.write(b"changed")
            output = Path(temporary) / "result"
            with self.assertRaisesRegex(ValueError, "input_hash_mismatch"):
                run(source, output, input_pins=pins)
            self.assertFalse(output.exists())

    def test_last_family_frozen_mismatch_leaves_no_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            pins = bundle(source, bad_last_action=True)
            output = Path(temporary) / "result"
            with self.assertRaisesRegex(ValueError, "frozen_action_mismatch"):
                run(source, output, input_pins=pins)
            self.assertFalse(output.exists())

    def test_descriptor_cannot_redirect_analysis_into_audit(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            pins = bundle(source, bad_descriptor=True)
            output = Path(temporary) / "result"
            with self.assertRaisesRegex(ValueError, "invalid_group_descriptor"):
                run(source, output, input_pins=pins)
            self.assertFalse(output.exists())

    def test_existing_or_source_nested_output_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source"
            pins = bundle(source)
            for output in (Path(temporary), source / "new-output"):
                with self.subTest(output=output), self.assertRaisesRegex(ValueError, "invalid_output"):
                    run(source, output, input_pins=pins)


if __name__ == "__main__":
    unittest.main()
