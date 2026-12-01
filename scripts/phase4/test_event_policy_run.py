import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from scripts.phase4.event_policy_metrics import actions
from scripts.phase4.event_policy_projector import FEATURE_NAMES, policy
from scripts.phase4.event_policy_run import prepare


class FrozenBoundaryTests(unittest.TestCase):
    def test_audit_cannot_generate_before_selection(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch(
                "scripts.phase4.event_policy_run.verify",
                return_value={
                    "seeds": {"audit": [1]},
                    "prevalences": [0.01],
                    "stress": ["primary"],
                    "rows_per_group": 60000,
                },
            ),
            patch("scripts.phase4.event_policy_world.world", side_effect=AssertionError("audit opened")),
        ):
            with self.assertRaisesRegex(ValueError, "audit_before_selection"):
                prepare(Path(temp), "audit")

    def test_shared_rules_exact_at_threshold_boundaries(self):
        for value in (0.7, np.nextafter(0.7, 0), np.nextafter(0.7, 1), 0.8, 3.0, np.nextafter(3.0, 0)):
            f = {name: 0 for name in FEATURE_NAMES}
            f.update(
                recipient_new=1,
                device_changed=1,
                amount_to_settled_median=value,
                bank_credit_inflow_24h=1,
                spend_to_inflow_24h=value,
            )
            data = {"X": np.asarray([[f[n] for n in FEATURE_NAMES]], dtype=np.float64), "y": np.array([0])}
            config = dict(mode="rules", strength=1, reaction="verify")
            self.assertEqual(actions(data, config)[0] > 0, policy(f, config)["action"] != "allow")


class LegacyMappingTests(unittest.TestCase):
    def test_old_unknown_zero_becomes_nan_in_common_schema(self):
        from contextlib import nullcontext

        from scripts.phase4.event_policy_run import old_data

        x = np.zeros((1, 97))
        x[0, 0] = 0.29
        x[0, 9] = 1
        x[0, 10] = 1
        z = {"X": x, "part": np.array(["validation"]), "is_fraud": np.array([0])}
        p = {"old32": [dict(world="nominal", path="fixture", sha256="same")]}
        with (
            patch("scripts.phase4.event_policy_run.digest", return_value="same"),
            patch("scripts.phase4.event_policy_run.np.load", return_value=nullcontext(z)),
        ):
            actual = old_data(p)[0][1][0]
        self.assertEqual(actual[0], 29)
        self.assertTrue(np.isnan(actual[1]))
        self.assertTrue(np.isnan(actual[3]))
        self.assertEqual(actual[[2, 4]].tolist(), [1, 1])


class SelectionSafetyTests(unittest.TestCase):
    def test_feasible_model_beats_infeasible_rules_and_found_fraud_does_not_open_rp3(self):
        from scripts.phase4.event_policy_run import select, write

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = root / "models/M1-0"
            model.mkdir(parents=True)
            write(model / "state.json", {"status": "complete"})
            write(
                model / "choice.json",
                {
                    "config": {"mode": "ml", "reaction": "verify", "threshold": 0.5},
                    "feasible": True,
                    "macro_recall": 0.8,
                },
            )
            np.savez(model / "tuning-scores.npz", **{"0": np.ones(120)})
            d = {
                "X": np.zeros((120, 27)),
                "sequence": np.concatenate([np.zeros((60, 32, 4)), np.ones((60, 32, 4))]),
                "y": np.array([0] * 60 + [1] * 60),
            }
            baseline = {
                "config": {"mode": "rules", "reaction": "verify", "strength": 1},
                "feasible": False,
                "macro_recall": 1.0,
            }
            with (
                patch("scripts.phase4.event_policy_run.verify", return_value={"rules": [], "fit_schedule": ["M1-0"]}),
                patch("scripts.phase4.event_policy_run.data_paths", return_value=["unused"]),
                patch("scripts.phase4.event_policy_run.load_data", return_value=d),
                patch("scripts.phase4.event_policy_metrics.choose", return_value=baseline),
                patch("scripts.phase4.event_policy_metrics.actions", return_value=d["y"]),
            ):
                result = select(root)
            self.assertEqual(result["selected"]["name"], "M1-0")
            self.assertEqual(result["rp3"]["collision_fraud"], 0)
            self.assertEqual(result["rp3"]["status"], "not_applicable_no_demonstrated_aggregate_information_loss")

    def test_missing_fit_cannot_become_quality_negative(self):
        from scripts.phase4.event_policy_run import select

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("scripts.phase4.event_policy_run.verify", return_value={"rules": [], "fit_schedule": ["M1-0"]}),
            patch("scripts.phase4.event_policy_run.data_paths", return_value=[]),
            patch("scripts.phase4.event_policy_metrics.choose", return_value={}),
        ):
            with self.assertRaisesRegex(ValueError, "incomplete_fit_schedule"):
                select(Path(tmp))


class SchedulerFailureTests(unittest.TestCase):
    def test_first_worker_error_stops_later_fit_attempts(self):
        from scripts.phase4.event_policy_run import run, write

        p = {"resources": {}, "budgets": {"main_seconds": 5400}, "fit_schedule": ["M0-0", "M0-1"]}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / "data/train/pilot.json", {"generation_seconds": 1})

            def outcome(*args, **kwargs):
                return {"status": "incomplete" if kwargs.get("is_fit") else "succeeded"}

            with (
                patch("scripts.phase4.event_policy_run.verify", return_value=p),
                patch("scripts.phase4.event_policy_run.check_preflight"),
                patch("scripts.phase4.event_policy_run.ResourceLimits.from_protocol"),
                patch("scripts.phase4.event_policy_run.supervise_stage", side_effect=outcome) as worker,
            ):
                result = run(root)
            self.assertEqual(result["failed_fits"], ["M0-0"])
            self.assertEqual(sum(call.kwargs.get("is_fit", False) for call in worker.call_args_list), 1)


class RegistrationBindingTests(unittest.TestCase):
    def test_recovery_and_amendment_tamper_rejected(self):
        from scripts.phase4.event_policy_run import digest, verify, write

        for kind in ("recovery", "amendment"):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                write(root / "protocol.json", {})
                write(root / f"{kind}.json", {"compute_seconds_already_used": 123})
                write(
                    root / "registration.json",
                    {
                        "protocol_sha256": digest(root / "protocol.json"),
                        "sources": {},
                        kind + "_sha256": digest(root / f"{kind}.json"),
                    },
                )
                self.assertEqual(verify(root), {})
                write(root / f"{kind}.json", {"compute_seconds_already_used": 0})
                with self.assertRaisesRegex(ValueError, kind + "_changed"):
                    verify(root)
