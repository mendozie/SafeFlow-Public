"""Domain augmentation preserves event/case membership and per-event weight."""

import unittest

import numpy as np

from scripts.phase4.lab_quality_cycle6 import stack_augmented_training


class AugmentedTrainingTest(unittest.TestCase):
    def test_five_aligned_worlds_keep_total_event_weight_one(self):
        base = (np.asarray([[1.0], [2.0]]), np.asarray([0, 1]),
                np.asarray([0, 1]), np.asarray(["g", "g"]),
                np.asarray(["e1", "e2"]), np.asarray(["c1", "c2"]))
        copies = [(base[0] + i, *base[1:]) for i in range(5)]
        matrix, labels, weights = stack_augmented_training(copies)
        self.assertEqual(matrix.shape, (10, 1))
        self.assertEqual(labels.tolist(), [0, 1] * 5)
        self.assertEqual(weights.tolist(), [0.2] * 10)
        self.assertAlmostEqual(sum(weights[::2]), 1.0)
        self.assertAlmostEqual(sum(weights[1::2]), 1.0)

    def test_misaligned_identity_or_label_is_rejected(self):
        base = (np.asarray([[1.0]]), np.asarray([1]), np.asarray([1]),
                np.asarray(["g"]), np.asarray(["e1"]), np.asarray(["c1"]))
        wrong = (np.asarray([[2.0]]), np.asarray([0]), np.asarray([1]),
                 np.asarray(["g"]), np.asarray(["e1"]), np.asarray(["c1"]))
        with self.assertRaises(ValueError):
            stack_augmented_training([base, wrong])

    def test_same_event_id_in_distinct_groups_is_valid(self):
        base = (np.asarray([[1.0], [2.0]]), np.asarray([0, 1]),
                np.asarray([0, 1]), np.asarray(["g1", "g2"]),
                np.asarray(["e1", "e1"]), np.asarray(["c1", "c1"]))
        matrix, labels, weights = stack_augmented_training([base, base])
        self.assertEqual(matrix.shape, (4, 1))
        self.assertEqual(weights.tolist(), [0.5] * 4)


if __name__ == "__main__":
    unittest.main()
