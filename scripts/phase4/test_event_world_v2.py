import unittest

import numpy as np

from scripts.phase4.event_executor_v2 import execute_timeline
from scripts.phase4.event_world_v2 import make_owner_plan, world_v2


class WorldContractTests(unittest.TestCase):
    def test_twenty_rows_exact_truth_and_identity_stress(self):
        primary, meta = world_v2(3, 0.05, 301001, split="fixture", include_prefix=True)
        identity, _ = world_v2(3, 0.05, 301001, split="fixture", stress="S1", include_prefix=True)
        self.assertEqual(primary["X"].shape, (60, 27))
        self.assertEqual(primary["X_prefix179"].shape, (60, 179))
        self.assertEqual(primary["y"].sum(), 3)
        self.assertEqual(np.unique(primary["owner"], return_counts=True)[1].tolist(), [20, 20, 20])
        self.assertEqual(primary["position"].tolist(), list(range(20)) * 3)
        for key in primary:
            np.testing.assert_equal(primary[key], identity[key])
        self.assertEqual(len(meta["owner_diagnostics"]), 3)

    def test_matched_lawful_twins_have_identical_public_money_histories(self):
        for scenario in ("app", "ato"):
            attacked, diag = make_owner_plan(301001, "fixture", 0, scenario)
            twin, _ = make_owner_plan(301001, "fixture", 0, "lawful", kernel_override=diag["effective_kernel"])
            self.assertEqual(attacked, twin)
            left = execute_timeline(attacked, retain_trace=True)
            right = execute_timeline(twin, retain_trace=True)
            self.assertEqual(left["history"], right["history"])
            self.assertEqual(left["credit"], right["credit"])
            self.assertEqual(left["money"], right["money"])
            for a, b in zip(left["rows"], right["rows"]):
                np.testing.assert_equal(a["X_prefix"], b["X_prefix"])

    def test_no_shift_preserves_ordinary_urgency_and_phase_is_not_fixed(self):
        support = set()
        no_shift = 0
        for owner in range(12):
            lawful, normal = make_owner_plan(301001, "fixture", owner)
            app, private = make_owner_plan(301001, "fixture", owner, "app", stress="S3")
            support.update(normal["phase_slots"])
            self.assertEqual(normal["phase_slots"], private["phase_slots"])
            self.assertEqual(normal["baseline_urgent"], private["baseline_urgent"])
            if not private["app_shift"]:
                no_shift += 1
                self.assertEqual(lawful, app)
        self.assertGreater(no_shift, 0)
        self.assertGreater(len(support), 10)
        self.assertTrue(support - {10, 11, 12})

    def test_stress_paired_truth_and_funding_delayed_after_all_assessments(self):
        reference, _ = world_v2(3, 0.15, 301002, split="fixture", include_prefix=False)
        for stress in ("S2", "S3", "S4"):
            changed, meta = world_v2(3, 0.15, 301002, split="fixture", stress=stress, include_prefix=False)
            for key in (
                "y",
                "owner",
                "position",
                "instruction",
                "scenario",
                "case",
                "response",
                "delay",
                "observed",
                "funding",
                "account",
            ):
                np.testing.assert_equal(reference[key], changed[key])
            self.assertEqual(changed["y"].sum(), 9)
            if stress == "S4":
                for item in meta["trace"]:
                    last = max(
                        event["at"]
                        for event in item["plan"]["events"]
                        if event["kind"] == "attempt" and event["assessed"]
                    )
                    funding = next(event for event in item["plan"]["events"] if event["kind"] == "funding")
                    self.assertGreater(funding["at"], last)

    def test_slow_gap_applies_identically_to_lawful_and_fraud_kernel(self):
        for scenario in ("app", "ato"):
            attacked, diag = make_owner_plan(301001, "fixture", 0, scenario, stress="S2")
            twin, _ = make_owner_plan(
                301001, "fixture", 0, "lawful", stress="S2", kernel_override=diag["effective_kernel"]
            )
            self.assertEqual(attacked, twin)

    def test_private_case_assignment_does_not_change_noncase_owner_plans(self):
        lawful, _ = world_v2(3, 0, 301001, split="fixture", include_prefix=False)
        mixed, meta = world_v2(3, 0.05, 301001, split="fixture", include_prefix=False)
        noncase = [diag["owner"] for diag in meta["owner_diagnostics"] if diag["private_scenario"] == "lawful"]
        self.assertEqual(len(noncase), 2)
        for owner in noncase:
            mask = lawful["owner"] == owner
            for key in ("X", "instruction", "eligible", "response", "delay", "account", "funding", "time_days"):
                np.testing.assert_equal(lawful[key][mask], mixed[key][mask])
