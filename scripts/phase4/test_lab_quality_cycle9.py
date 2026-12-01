"""The ranker exports bounded uncalibrated scores without silent tie creation."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from scripts.phase4.lab_quality_cycle9 import raw_to_unit_scores
from scripts.phase4.lab_quality_cycle9_fit import save_raw_controls_then_transform


class RankerScoreTest(unittest.TestCase):
    def test_fixed_sigmoid_is_monotone_without_probability_claim(self):
        scores = raw_to_unit_scores(np.array([-2.0, 0.0, 2.0]))
        np.testing.assert_allclose(scores, [0.11920292202211755, 0.5,
                                            0.8807970779778823])
        self.assertTrue(np.all(np.diff(scores) > 0))

    def test_distinct_raw_scores_must_not_collapse_after_transform(self):
        with self.assertRaisesRegex(ValueError, "collide"):
            raw_to_unit_scores(np.array([1000.0, 1001.0]))
        with self.assertRaisesRegex(ValueError, "finite"):
            raw_to_unit_scores(np.array([0.0, np.inf]))

    def test_raw_controls_survive_rejected_sigmoid_collision(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary)
            controls = {"nominal": {"raw_scores": np.array([1000.0, 1001.0]),
                                    "event_ids": np.array(["a", "b"])}}
            with self.assertRaisesRegex(ValueError, "collide"):
                save_raw_controls_then_transform(path, controls)
            with np.load(path / "raw-controls.npz", allow_pickle=False) as saved:
                np.testing.assert_array_equal(saved["nominal_raw_scores"], [1000.0, 1001.0])
                np.testing.assert_array_equal(saved["nominal_event_ids"], ["a", "b"])


if __name__ == "__main__":
    unittest.main()
