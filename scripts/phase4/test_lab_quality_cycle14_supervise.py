"""Cycle14 orchestration tests use fake workers and isolated filesystem output."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from safeflow.experiment import write_json
from scripts.phase4 import lab_quality_cycle14_supervise as supervisor
from scripts.phase4.lab_quality_cycle5 import PROTOCOL, read_json

ORDER = [
    "observation_mixture_xgb",
    "weighting_pilot_xgb",
    "robust_weights_xgb",
    "sequence_xgb",
    "linear_logistic",
    "linear_pauc",
]


def protocol():
    roles = ["candidate", "pilot", "candidate", "candidate", "control", "candidate"]
    return {
        "candidates": {name: {"role": role} for name, role in sorted(zip(ORDER, roles))},
        "candidate_order": ORDER[:],
        "maximum_outer_fit_attempts": 6,
        "maximum_inner_classifier_fits": 10,
        "training_worlds": ["nominal"],
        "resources": read_json(PROTOCOL)["resources"] | {"per_fit_wall_seconds": 300},
    }


def fake_workers(output, calls, *, fail_pilot=False):
    def launch(root, command, *, stage, **kwargs):
        calls.append(stage)
        operation = command[3]
        failed = fail_pilot and stage == "fit-weighting_pilot_xgb"
        if operation == "--fit" and not failed:
            name = command[-1]
            directory = output / "candidates" / name
            if directory.exists():
                raise AssertionError("supervisor created the normal fit directory too early")
            directory.mkdir(parents=True)
            write_json(
                directory / "state.json",
                {
                    "status": "complete",
                    "fit_attempted": True,
                    "inner_classifier_limit": 1 if name.startswith("linear_") else 2,
                },
            )
        elif operation == "--reload":
            write_json(output / "candidates" / command[-1] / "fresh-reload.json", {"verified": True})
        elif operation == "--select":
            write_json(output / "selection.json", {"development_selected": None})
        elif operation == "--sensitivity":
            write_json(output / "sensitivity.json", {"status": "not_required_no_development_winner"})
        return {
            "stage": stage,
            "status": "failed" if failed else "succeeded",
            "reason": "synthetic failed worker" if failed else None,
            "limit_exceeded": None,
        }

    return launch


class SupervisorTests(unittest.TestCase):
    def setUp(self):
        silent = patch("builtins.print")
        silent.start()
        self.addCleanup(silent.stop)

    def test_exact_roles_names_budgets_and_order_are_validated(self):
        self.assertEqual(supervisor.validated_order(protocol()), tuple(ORDER))
        malformed = []
        for name, role in (("weighting_pilot_xgb", "candidate"), ("linear_logistic", "candidate")):
            value = protocol()
            value["candidates"][name]["role"] = role
            malformed.append(value)
        missing = protocol()
        del missing["candidates"]["linear_pauc"]
        malformed.extend(
            [
                missing,
                protocol() | {"maximum_outer_fit_attempts": 7},
                protocol() | {"maximum_inner_classifier_fits": 11},
                protocol() | {"candidate_order": ORDER[:-1] + [ORDER[0]]},
            ]
        )
        for value in malformed:
            with self.subTest(value=value):
                with tempfile.TemporaryDirectory() as directory:
                    with (
                        patch.object(supervisor, "verified", return_value=({}, value)),
                        patch.object(supervisor, "supervise_stage") as launch,
                    ):
                        with self.assertRaises(ValueError):
                            supervisor.run_all(Path(directory))
                        launch.assert_not_called()

    def test_consumed_fit_cannot_be_reserved_again(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            supervisor.reserve_fit_attempt(output, ORDER[0], protocol())
            before = (output / "fit-attempts.json").read_bytes()
            with self.assertRaisesRegex(ValueError, "already consumed"):
                supervisor.reserve_fit_attempt(output, ORDER[0], protocol())
            self.assertEqual(before, (output / "fit-attempts.json").read_bytes())
            self.assertFalse((output / "candidates").exists())

    def test_resource_caps_are_rejected_before_worker_launch(self):
        for field, excessive in (("per_fit_wall_seconds", 301), ("sampled_total_rss_bytes", 5 * 1024**3 + 1)):
            value = protocol()
            value["resources"][field] = excessive
            with tempfile.TemporaryDirectory() as directory:
                with (
                    patch.object(supervisor, "verified", return_value=({}, value)),
                    patch.object(supervisor, "supervise_stage") as launch,
                ):
                    with self.assertRaisesRegex(ValueError, "resources exceed"):
                        supervisor.run_all(Path(directory))
                    launch.assert_not_called()

    def test_invalid_schedule_is_rejected_before_any_worker_launch(self):
        bad = protocol()
        bad["candidate_order"] = sorted(ORDER)
        with tempfile.TemporaryDirectory() as directory:
            with (
                patch.object(supervisor, "verified", return_value=({}, bad)),
                patch.object(
                    supervisor,
                    "supervise_stage",
                    side_effect=AssertionError("worker launched before schedule validation"),
                ) as launch,
            ):
                with self.assertRaisesRegex(ValueError, "pilot"):
                    supervisor.run_all(Path(directory))
                launch.assert_not_called()

    def test_explicit_order_and_always_supervised_sensitivity(self):
        with tempfile.TemporaryDirectory() as directory:
            output, calls = Path(directory), []
            with (
                patch.object(supervisor, "verified", return_value=({}, protocol())),
                patch.object(supervisor, "supervise_stage", side_effect=fake_workers(output, calls)),
            ):
                supervisor.run_all(output)
            self.assertEqual([name[4:] for name in calls if name.startswith("fit-")], ORDER)
            self.assertEqual(calls[-2:], ["selection", "sensitivity"])

    def test_fit_is_reserved_before_worker_launch_and_reruns_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            output, calls = Path(directory), []
            original = fake_workers(output, calls)

            def checked_launch(root, command, *, stage, **kwargs):
                if kwargs.get("is_fit"):
                    ledger = read_json(output / "fit-attempts.json")
                    self.assertEqual(ledger["attempts"][-1]["candidate_id"], command[-1])
                    self.assertLessEqual(len(ledger["attempts"]), 6)
                    self.assertLessEqual(sum(row["inner_classifier_limit"] for row in ledger["attempts"]), 10)
                return original(root, command, stage=stage, **kwargs)

            with (
                patch.object(supervisor, "verified", return_value=({}, protocol())),
                patch.object(supervisor, "supervise_stage", side_effect=checked_launch),
            ):
                supervisor.run_all(output)
                with self.assertRaisesRegex(ValueError, "untouched"):
                    supervisor.run_all(output)
            summary = read_json(output / "supervision-summary.json")
            self.assertEqual(summary["fit_attempts_consumed"], 6)
            self.assertEqual(summary["inner_classifier_attempt_upper_bound"], 10)

    def test_worker_failure_before_state_retains_failure_and_skips_dependency(self):
        with tempfile.TemporaryDirectory() as directory:
            output, calls = Path(directory), []
            with (
                patch.object(supervisor, "verified", return_value=({}, protocol())),
                patch.object(supervisor, "supervise_stage", side_effect=fake_workers(output, calls, fail_pilot=True)),
            ):
                supervisor.run_all(output)
            self.assertEqual(
                read_json(output / "candidates/weighting_pilot_xgb/state.json")["status"], "implementation_failed"
            )
            self.assertEqual(
                read_json(output / "candidates/robust_weights_xgb/state.json")["status"], "not_run_dependency"
            )
            self.assertNotIn("fit-robust_weights_xgb", calls)
            summary = read_json(output / "supervision-summary.json")
            self.assertEqual(summary["fit_attempts_consumed"], 5)
            self.assertEqual(summary["worker_reported_fit_attempts"], 4)
            self.assertEqual(calls[-1], "sensitivity")


if __name__ == "__main__":
    unittest.main()
