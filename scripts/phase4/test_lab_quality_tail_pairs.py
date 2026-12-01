"""Pair IDs and weights remain stable across public train-row permutations."""

import unittest

import numpy as np
from catboost import Pool

from scripts.phase4.lab_quality_tail_pairs import build_tail_pairs


def fixture():
    rows = []
    for world in ("w3", "w1", "w5", "w2", "w4"):
        for event_id, label, score in (
            ("p1", 1, 0.7),
            ("n2", 0, 0.2),
            ("n0", 0, 0.9),
            ("p0", 1, 0.8),
            ("n3", 0, 0.1),
            ("n1", 0, 0.3),
        ):
            rows.append((world, "dataset-a", event_id, label, score, "train", 0.2))
    return rows


def build(rows, **overrides):
    columns = list(zip(*rows, strict=True))
    arguments = dict(
        worlds=columns[0],
        datasets=columns[1],
        event_ids=columns[2],
        labels=columns[3],
        scores=columns[4],
        parts=columns[5],
        sample_weights=columns[6],
        hard_fraction=0.25,
        hard_per_positive=1,
        uniform_per_positive=1,
        seed=9109,
    )
    arguments.update(overrides)
    return build_tail_pairs(**arguments)


class TailPairsTest(unittest.TestCase):
    def test_pairs_reference_sorted_pool_rows_and_preserve_positive_mass(self):
        rows = fixture()
        result = build(rows)
        sorted_rows = [rows[index] for index in result["order"]]
        self.assertEqual(len(result["pairs"]), 20)
        self.assertEqual(result["pairs"].shape, (20, 2))
        self.assertEqual(result["group_ids"].tolist(), sorted(result["group_ids"].tolist()))
        self.assertEqual(len(set(result["group_ids"])), 5)
        np.testing.assert_allclose(result["pairs_weight"], np.full(20, 0.1))
        for positive, negative in result["pairs"]:
            self.assertEqual(sorted_rows[positive][3], 1)
            self.assertEqual(sorted_rows[negative][3], 0)
            self.assertEqual(sorted_rows[positive][0], sorted_rows[negative][0])
        for positive in {pair[0] for pair in result["pairs"]}:
            chosen = [sorted_rows[negative][2] for winner, negative in result["pairs"] if winner == positive]
            self.assertEqual(len(chosen), len(set(chosen)))
            self.assertIn("n0", chosen)
        permutation = np.random.default_rng(21).permutation(len(rows))
        shuffled = build([rows[index] for index in permutation])
        np.testing.assert_array_equal(shuffled["pairs"], result["pairs"])
        np.testing.assert_array_equal(shuffled["pairs_weight"], result["pairs_weight"])
        np.testing.assert_array_equal(shuffled["group_ids"], result["group_ids"])

    def test_original_event_positive_pair_mass_is_one_across_five_worlds(self):
        rows = fixture()
        result = build(rows)
        sorted_rows = [rows[index] for index in result["order"]]
        total = {}
        for (positive, _), weight in zip(result["pairs"], result["pairs_weight"], strict=True):
            event_id = sorted_rows[positive][2]
            total[event_id] = total.get(event_id, 0.0) + weight
        self.assertEqual(set(total), {"p0", "p1"})
        np.testing.assert_allclose(list(total.values()), [1.0, 1.0])
        self.assertEqual(result["audit"]["pairs"], 20)
        self.assertEqual(result["audit"]["hard_pairs"], 10)
        self.assertEqual(result["audit"]["uniform_pairs"], 10)

    def test_rejects_split_or_alignment_or_nonfinite_train_values(self):
        rows = fixture()
        cases = (
            rows[:-1],
            [(*row[:5], "validation", row[6]) if index == 0 else row for index, row in enumerate(rows)],
            [(*row[:6], 0.3) if index == 0 else row for index, row in enumerate(rows)],
            [(*row[:3], 0, *row[4:]) if index == 0 else row for index, row in enumerate(rows)],
            [(*row[:4], np.inf, *row[5:]) if index == 0 else row for index, row in enumerate(rows)],
            [*rows[:-1], rows[0]],
        )
        for index, case in enumerate(cases):
            with self.subTest(case=index), self.assertRaises(ValueError):
                build(case)

    def test_tie_break_and_insufficient_negative_pools_are_explicit(self):
        rows = [(*row[:4], 0.9, *row[5:]) if row[2] == "n1" else row for row in fixture()]
        result = build(rows, hard_fraction=0.5, hard_per_positive=2, uniform_per_positive=0)
        sorted_rows = [rows[index] for index in result["order"]]
        losers = {sorted_rows[index][2] for _, index in result["pairs"]}
        self.assertEqual(losers, {"n0", "n1"})
        with self.assertRaisesRegex(ValueError, "insufficient distinct"):
            build(rows, hard_per_positive=2)
        with self.assertRaisesRegex(ValueError, "insufficient distinct"):
            build(rows, uniform_per_positive=4)

    def test_uniform_only_control_remains_bounded_and_distinct(self):
        rows = fixture()
        result = build(rows, hard_fraction=0.0, hard_per_positive=0, uniform_per_positive=2)
        self.assertEqual(result["pairs"].shape, (20, 2))
        self.assertEqual(result["audit"]["hard_pairs"], 0)
        self.assertEqual(result["audit"]["uniform_pairs"], 20)

    def test_catboost_pool_accepts_ordered_groups_and_explicit_pairs_without_fit(self):
        rows = fixture()
        result = build(rows)
        x = np.arange(len(rows) * 2, dtype=np.float32).reshape(-1, 2)
        labels = np.asarray([row[3] for row in rows])
        pool = Pool(
            x[result["order"]],
            label=labels[result["order"]],
            group_id=result["group_ids"],
            pairs=result["pairs"],
            pairs_weight=result["pairs_weight"],
        )
        self.assertEqual(pool.num_row(), len(rows))
        self.assertEqual(pool.num_col(), 2)

    def test_same_public_event_id_in_other_dataset_never_crosses_pair_group(self):
        first = fixture()
        second = [(row[0], "dataset-b", *row[2:]) for row in first]
        rows = [*first, *second]
        result = build(rows)
        sorted_rows = [rows[index] for index in result["order"]]
        self.assertEqual(result["pairs"].shape, (40, 2))
        self.assertEqual(len(set(result["group_ids"])), 10)
        for winner, loser in result["pairs"]:
            self.assertEqual(sorted_rows[winner][:2], sorted_rows[loser][:2])


if __name__ == "__main__":
    unittest.main()
