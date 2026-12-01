"""New train seeds cannot reuse old identities or each other's identities."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from safeflow.experiment import write_jsonl
from scripts.phase4.lab_quality_cycle10 import append_density_85, audit_identities
from scripts.phase4.lab_quality_receiver_graph import project_receiver_graph
from scripts.phase4.lab_quality_report_density import REPORT_DENSITY_FEATURE_NAMES


class TrainSeedIdentityTest(unittest.TestCase):
    def test_same_seed_prevalence_overlap_is_recorded_but_other_seeds_are_disjoint(self):
        old = {"83001": {"events": {"old-e"}, "cases": {"old-c"}, "sources": {"old-s"}}}
        new = {
            "83004": [
                {"events": {"new-e", "new-e2"}, "cases": {"new-c"}, "sources": {"new-s"}},
                {"events": {"new-e", "new-e3"}, "cases": {"new-c"}, "sources": {"new-s"}},
            ],
            "83005": [
                {"events": {"other-e"}, "cases": {"other-c"}, "sources": {"other-s"}},
            ],
        }
        audit = audit_identities(old, new)
        self.assertEqual(audit["new_event_instances"], 5)
        self.assertEqual(audit["new_distinct_events"], 4)
        self.assertEqual(audit["same_seed_cross_prevalence_event_overlap"]["83004"], 1)

    def test_old_or_other_new_seed_overlap_fails(self):
        old = {"83001": {"events": {"old-e"}, "cases": {"old-c"}, "sources": {"old-s"}}}
        base = {"events": {"e4"}, "cases": {"c4"}, "sources": {"s4"}}
        with self.assertRaisesRegex(ValueError, "old"):
            audit_identities(
                old,
                {
                    "83004": [dict(base, events={"old-e"})],
                    "83005": [dict(base, events={"e5"}, cases={"c5"}, sources={"s5"})],
                },
            )
        with self.assertRaisesRegex(ValueError, "new seeds"):
            audit_identities(old, {"83004": [base], "83005": [dict(base, events={"e5"}, cases={"c5"})]})

    def test_public_projection_keeps_old_71_and_rejects_tampered_receiver_history(self):
        events = [
            {
                "event_id": "prior",
                "target_account_id": "A",
                "occurred_at": "2026-01-05T12:00:00Z",
                "money": {"amount_minor": "100000000", "currency": "RUB"},
            },
            {
                "event_id": "decision",
                "target_account_id": "A",
                "occurred_at": "2026-01-10T12:00:00Z",
                "money": {"amount_minor": "10000", "currency": "RUB"},
            },
        ]
        receiver = project_receiver_graph(events, [], [])
        old = np.zeros((2, 71), dtype=np.float64)
        old[:, 65:71] = receiver
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            public = directory / "public"
            public.mkdir()
            write_jsonl(public / "events.jsonl", events)
            write_jsonl(public / "receiver-logins.jsonl", [])
            write_jsonl(public / "receiver-reports.jsonl", [])
            source, target = directory / "source.npz", directory / "target.npz"
            np.savez_compressed(
                source,
                X=old,
                observed_labels=np.array([0, 1]),
                is_fraud=np.array([0, 1]),
                part=np.array(["train", "train"]),
                event_ids=np.array(["prior", "decision"]),
                case_ids=np.array(["a", "b"]),
            )
            audit = append_density_85(source, public, target)
            self.assertTrue(audit["old_71_preserved"])
            with np.load(target, allow_pickle=False) as saved:
                self.assertEqual(saved["X"].shape, (2, 85))
                np.testing.assert_array_equal(saved["X"][:, :71], old)
                count_index = 71 + REPORT_DENSITY_FEATURE_NAMES.index("receiver_direct_incoming_attempt_count_30d_lag")
                self.assertEqual(saved["X"][1, count_index], 1.0)
            old[1, 65] = 1.0
            np.savez_compressed(
                source,
                X=old,
                observed_labels=np.array([0, 1]),
                is_fraud=np.array([0, 1]),
                part=np.array(["train", "train"]),
                event_ids=np.array(["prior", "decision"]),
                case_ids=np.array(["a", "b"]),
            )
            with self.assertRaisesRegex(AssertionError, "receiver parity"):
                append_density_85(source, public, target)


if __name__ == "__main__":
    unittest.main()
