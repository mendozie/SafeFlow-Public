import unittest
from copy import deepcopy

import numpy as np

from scripts.phase4.bank_feasibility_observations import manual_observation_plan
from scripts.phase4.event_executor_v2 import execute_timeline
from scripts.phase4.event_policy_projector import FEATURE_NAMES, project
from scripts.phase4.event_prefix_v2 import PREFIX_FEATURE_NAMES, project_prefix
from scripts.phase4.event_world_v2 import make_owner_plan


def public_plan(events):
    return dict(
        owner_id="owner",
        cash_account_id="cash",
        credit_account_id="card",
        start_at="2026-01-01T00:00:00+03:00",
        initial_cash_minor=100000,
        credit_limit_minor=1000000,
        initial_known_recipients=["recipient"],
        events=events,
    )


def attempt(iid, at, amount=1000, **updates):
    event = dict(
        kind="attempt",
        instruction_id=iid,
        at=at,
        amount_minor=amount,
        account_id="cash",
        operation_kind="transfer",
        recipient_id="recipient",
        device_changed=True,
        response="confirm",
        response_delay=40,
        completion_delay_seconds=0,
        terminal="settle",
        assessed=True,
    )
    event.update(updates)
    return event


class ManualObservationPlanTests(unittest.TestCase):
    def test_only_unrecorded_initial_familiarity_and_device_are_removed(self):
        source = public_plan(
            [
                attempt("first", "2026-01-02T12:00:00+03:00"),
                attempt("warmup", "2026-01-02T12:01:00+03:00", device_changed=False, assessed=False),
            ]
        )
        before = deepcopy(source)
        observed = manual_observation_plan(source)
        self.assertEqual(observed["initial_known_recipients"], [])
        self.assertIsNone(observed["events"][0]["device_changed"])
        self.assertIsNone(observed["events"][1]["device_changed"])
        self.assertEqual(source, before)
        expected = deepcopy(before)
        expected["initial_known_recipients"] = []
        expected["events"][0]["device_changed"] = None
        expected["events"][1]["device_changed"] = None
        self.assertEqual(observed, expected)

    def test_private_metadata_cannot_be_forwarded_to_the_executor(self):
        for field, value in (("y", True), ("phase_slots", [10, 11, 12]), ("private_scenario", "ato")):
            with self.subTest(location="plan", field=field):
                source = public_plan([])
                source[field] = value
                with self.assertRaisesRegex(ValueError, "nonpublic_plan_field"):
                    manual_observation_plan(source)
            with self.subTest(location="event", field=field):
                source = public_plan([attempt("first", "2026-01-02T12:00:00+03:00")])
                source["events"][0][field] = value
                with self.assertRaisesRegex(ValueError, "nonpublic_event_field"):
                    manual_observation_plan(source)

    def test_decline_does_not_make_recipient_known_but_settlement_does(self):
        source = public_plan(
            [
                attempt("declined", "2026-01-02T12:00:00+03:00", 200000),
                attempt("settled", "2026-01-02T12:01:00+03:00"),
                attempt("known", "2026-01-02T12:02:00+03:00"),
            ]
        )
        result = execute_timeline(manual_observation_plan(source), retain_trace=True)
        self.assertEqual([row["eligible"] for row in result["rows"]], [False, True, True])
        self.assertEqual([row["features"]["recipient_new"] for row in result["rows"]], [1, 1, 0])
        for row in result["rows"]:
            self.assertIsNone(row["features"]["device_changed"])
            self.assertEqual(row["features"]["device_changed_missing"], 1)
            prefix = dict(zip(PREFIX_FEATURE_NAMES, row["X_prefix"], strict=True))
            for slot in range(8):
                self.assertTrue(np.isnan(prefix[f"payment_{slot}_device_changed"]))
                self.assertEqual(prefix[f"payment_{slot}_device_missing"], 1)

    def test_literal_device_pair_is_distinguishable_before_and_identical_after_projection(self):
        left = public_plan([attempt("candidate", "2026-01-02T12:00:00+03:00")])
        right = deepcopy(left)
        right["events"][0]["device_changed"] = False
        raw_left = execute_timeline(left, retain_trace=True)
        raw_right = execute_timeline(right, retain_trace=True)
        self.assertNotEqual(raw_left["rows"][0]["features"], raw_right["rows"][0]["features"])
        self.assertEqual(manual_observation_plan(left), manual_observation_plan(right))
        observed_left = execute_timeline(manual_observation_plan(left), retain_trace=True)
        observed_right = execute_timeline(manual_observation_plan(right), retain_trace=True)
        self.assertEqual(observed_left["history"], observed_right["history"])
        self.assertEqual(observed_left["money"], observed_right["money"])
        np.testing.assert_equal(observed_left["rows"][0]["X_prefix"], observed_right["rows"][0]["X_prefix"])

    def test_old_world_ato_and_lawful_rapid_twins_collapse_without_private_metadata_input(self):
        for stress in ("primary", "S2"):
            for owner in (0, 1, 2):
                with self.subTest(stress=stress, owner=owner):
                    lawful, lawful_private = make_owner_plan(
                        301001, "fixture", owner, "lawful", stress=stress, kernel_override="rapid"
                    )
                    attacked, attacked_private = make_owner_plan(301001, "fixture", owner, "ato", stress=stress)
                    self.assertEqual(lawful_private["private_scenario"], "lawful")
                    self.assertEqual(attacked_private["private_scenario"], "ato")
                    self.assertEqual(lawful_private["phase_slots"], attacked_private["phase_slots"])
                    projected_lawful = manual_observation_plan(lawful)
                    projected_attacked = manual_observation_plan(attacked)
                    self.assertEqual(projected_lawful, projected_attacked)
                    left = execute_timeline(projected_lawful, retain_trace=True)
                    right = execute_timeline(projected_attacked, retain_trace=True)
                    self.assertEqual(len(left["rows"]), 20)
                    self.assertEqual(left["history"], right["history"])
                    self.assertEqual(left["money"], right["money"])
                    self.assertEqual(left["credit"], right["credit"])
                    self.assertEqual(left["cash_final_minor"], right["cash_final_minor"])
                    self.assertEqual(left["cash_reserved_minor"], right["cash_reserved_minor"])
                    for a, b in zip(left["rows"], right["rows"], strict=True):
                        np.testing.assert_equal(a["X"], b["X"])
                        np.testing.assert_equal(a["X_prefix"], b["X_prefix"])
                        self.assertEqual(a["eligible"], b["eligible"])
                        self.assertEqual(a["account"], b["account"])
                        self.assertEqual(a["instruction_id"], b["instruction_id"])

    def test_old_and_future_journal_entries_do_not_cross_the_candidate_cutoff(self):
        source = public_plan(
            [
                attempt("stale", "2026-01-01T01:00:00+03:00", 900),
                attempt("past", "2026-01-31T11:00:00+03:00", 1000),
                attempt("candidate", "2026-01-31T12:00:00+03:00", 500, completion_delay_seconds=120),
                attempt("same-clock-future", "2026-01-31T12:00:00+03:00", 700),
                attempt("future", "2026-01-31T12:01:00+03:00", 800),
            ]
        )
        observed = manual_observation_plan(source)
        result = execute_timeline(observed, retain_trace=True)
        candidate = next(
            row for row in result["history"] if row["kind"] == "attempt" and row["instruction_id"] == "candidate"
        )
        candidate = {**candidate, **candidate["payload"]}
        row = result["rows"][2]
        features = project(result["history"], candidate)
        self.assertEqual(features["settled_median_30d"], 1000)
        self.assertEqual(features["settled_count_24h"], 1)
        self.assertEqual(features["attempt_count_24h"], 1)
        np.testing.assert_equal(
            [np.nan if features[name] is None else features[name] for name in FEATURE_NAMES], row["X"]
        )
        full_history_prefix = project_prefix(
            result["history"], candidate, owned_recipient_ids={"cash"}, credit_account_ids={"card"}
        )
        np.testing.assert_equal(full_history_prefix, row["X_prefix"])
        changed = deepcopy(source)
        changed["events"][2].update(response="timeout", terminal="release")
        changed["events"][3]["amount_minor"] = 99999999
        changed["events"][4]["amount_minor"] = 88888888
        later_changed = execute_timeline(manual_observation_plan(changed))
        np.testing.assert_equal(later_changed["rows"][2]["X"], row["X"])
        np.testing.assert_equal(later_changed["rows"][2]["X_prefix"], row["X_prefix"])


if __name__ == "__main__":
    unittest.main()
