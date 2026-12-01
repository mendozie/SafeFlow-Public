import json
import unittest

import numpy as np

from scripts.phase4.event_policy_reporting import case_latency_summary, delay_summary, public_timestamps, queue_summary


class ReportingTests(unittest.TestCase):
    def test_case_detection_latency_separates_late_early_and_missed_cases(self):
        data = {"y": np.ones(6, dtype=np.int8), "case": np.repeat([0, 1, 2], 2)}
        result = case_latency_summary(data, np.array([0, 1, 1, 0, 0, 0]), [0, 10, 20, 30, 40, 50])
        self.assertEqual(result["fraud_cases"], 3)
        self.assertEqual(result["detected_cases"], 2)
        self.assertEqual(result["missed_cases"], 1)
        self.assertEqual(result["detected_before_next_attempt_cases"], 1)
        self.assertEqual(result["detected_before_next_attempt_recall"], 1 / 3)
        self.assertEqual(result["detected_cases_p50_seconds"], 5)
        self.assertEqual(result["detected_cases_p95_seconds"], 9.5)
        json.dumps(result)

    def test_timeout_is_hard_and_durations_do_not_overflow(self):
        data = {
            "response": np.array([0, 1, 2, 0]),
            "delay": np.array([30, 45, 60, 60], dtype=np.int16),
            "y": np.array([0, 0, 1, 1]),
            "eligible": np.ones(4, dtype=bool),
        }
        result = delay_summary(data, np.array([1, 2, 1, 2]))
        self.assertEqual(result["timeouts"], 1)
        self.assertEqual(result["durations_seconds"], [30, 45, 600, 86400])
        self.assertEqual(result["requests"], 4)
        self.assertEqual(result["by_action"]["verify"]["precision"], 0.5)

    def test_queue_half_open_intervals_release_before_arrival(self):
        self.assertEqual(
            queue_summary([0, 10, 10], [10, 10, 0]),
            {"peak_pending": 1, "time_weighted_mean_pending": 1.0, "horizon_seconds": 20.0, "pending_at_end": 0},
        )
        self.assertEqual(queue_summary([], [])["peak_pending"], 0)

    def test_overlapping_waits_have_expected_peak_and_time_weighted_mean(self):
        self.assertEqual(
            queue_summary([0, 5, 10], [20, 10, 5]),
            {"peak_pending": 3, "time_weighted_mean_pending": 1.75, "horizon_seconds": 20.0, "pending_at_end": 0},
        )

    def test_public_plan_timestamps_match_saved_instruction_order_in_each_stress(self):
        from scripts.phase4.event_policy_world import world

        for stress in ("primary", "S1", "S2", "S3", "S4"):
            with self.subTest(stress=stress):
                arrays, metadata = world(93001, 0.05, n=600, stress=stress)
                timestamps = public_timestamps(metadata, arrays["instruction"])
                self.assertEqual(len(timestamps), 600)
                by_owner = np.asarray(timestamps).reshape(30, 20)
                self.assertTrue(np.all(np.diff(by_owner, axis=1) >= 0))

    def test_public_plan_refuses_mismatched_saved_instruction_identity(self):
        from scripts.phase4.event_policy_world import world

        arrays, metadata = world(93001, 0.05, n=600)
        expected = arrays["instruction"].copy()
        expected[0] = "wrong-instruction"
        with self.assertRaisesRegex(ValueError, "public_plan_reconstruction_mismatch"):
            public_timestamps(metadata, expected)


if __name__ == "__main__":
    unittest.main()
