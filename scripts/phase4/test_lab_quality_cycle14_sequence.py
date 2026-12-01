"""Public causal contracts for H14-C; fixtures never train a research model."""

import copy
import json
import math
import unittest

import numpy as np

from scripts.phase4.lab_quality_cycle14_sequence import frozen_sequence_features, train_sequence_features


def event(index, *, seconds=None, minor=100, source="payer", target="payee"):
    return {
        "event_id": f"e{index}",
        "event_seq": index,
        "occurred_at": f"2026-01-01T00:00:{index if seconds is None else seconds:02d}+00:00",
        "source_account_id": source,
        "target_account_id": target,
        "money": {"amount_minor": str(minor), "currency": "RUB"},
    }


def stream(events, key="one", train=None):
    return {"key": key, "events": events, "train_mask": [True] * len(events) if train is None else train}


class CausalSequenceTests(unittest.TestCase):
    def test_scores_before_update_with_explicit_cold_start(self):
        features, state, audit = train_sequence_features([stream([event(1), event(2), event(3)])])
        values = features["one"]
        np.testing.assert_array_equal(values[:, 4:], [[1, 1, 1, 1], [0, 1, 0, 1], [0, 0, 0, 0]])
        np.testing.assert_array_equal(values[0, :4], [0, 0, 0, 0])
        self.assertAlmostEqual(values[1, 0], math.log(25))
        self.assertAlmostEqual(values[2, 0], -math.log(1.2 / 25.2))
        self.assertAlmostEqual(values[2, 1], math.log(25))
        self.assertEqual(audit["transition_updates"], [2, 1, 2, 1])
        np.testing.assert_allclose(audit["transition_weight"], [0.4, 0.2, 0.4, 0.2])

    def test_future_does_not_change_past_expanding_or_frozen_features(self):
        past = [event(1), event(2), event(3)]
        original, state, _ = train_sequence_features([stream(past)])
        extended, _, _ = train_sequence_features([stream([*past, event(4, minor=900000)])])
        np.testing.assert_array_equal(original["one"], extended["one"][:3])
        a = frozen_sequence_features(past, state)
        b = frozen_sequence_features([*past, event(4, minor=900000)], state)
        np.testing.assert_array_equal(a, b[:3])

    def test_tied_timestamps_across_streams_score_before_any_updates(self):
        rows = [event(1), event(2), event(3)]
        streams = [stream(rows, key=f"world-{i}") for i in range(5)]
        projected, state, audit = train_sequence_features(streams)
        single, single_state, _ = train_sequence_features([stream(rows)], event_weight=1)
        for values in projected.values():
            np.testing.assert_array_equal(values, single["one"])
        np.testing.assert_array_equal(state["counts"], single_state["counts"])
        self.assertEqual(audit["transition_updates"], [10, 5, 10, 5])
        np.testing.assert_array_equal(audit["transition_weight"], [2, 1, 2, 1])
        reverse, reverse_state, _ = train_sequence_features(list(reversed(streams)))
        self.assertEqual(state, reverse_state)
        for key in projected:
            np.testing.assert_array_equal(projected[key], reverse[key])

    def test_tied_payments_do_not_create_personal_peer_history(self):
        rows = [event(1, seconds=1, minor=100), event(2, seconds=1, minor=700), event(3, seconds=2)]
        result, _, audit = train_sequence_features([stream(rows)])
        np.testing.assert_array_equal(result["one"][:2, 4:], np.ones((2, 4)))
        np.testing.assert_array_equal(result["one"][2, 4:], [0, 1, 0, 1])
        self.assertEqual(audit["transition_updates"], [1, 0, 1, 0])

    def test_nontrain_history_can_score_but_cannot_fit_transition_counts(self):
        rows = [event(i) for i in range(1, 7)]
        values, state, audit = train_sequence_features([stream(rows, train=[True, False, True, True, True, False])])
        self.assertEqual(audit["transition_updates"], [2, 1, 2, 1])
        self.assertEqual(state["fit_train_events"], 4)
        np.testing.assert_array_equal(values["one"][2, 4:], [0, 0, 0, 0])
        # The three-event interval crossing the nontrain second payment has no fit mass.
        self.assertAlmostEqual(values["one"][3, 1], math.log(25))

    def test_frozen_projection_preserves_state_through_json_reload(self):
        rows = [event(i) for i in range(1, 5)]
        _, state, _ = train_sequence_features([stream(rows)])
        before = copy.deepcopy(state)
        first = frozen_sequence_features(rows, state)
        restored = json.loads(json.dumps(state))
        second = frozen_sequence_features(rows, restored)
        np.testing.assert_array_equal(first, second)
        self.assertEqual(state, before)
        state["counts"][0][1][1] += 1
        with self.assertRaisesRegex(ValueError, "hash"):
            frozen_sequence_features(rows, state)

    def test_private_labels_and_identifier_spelling_never_change_features(self):
        rows = [event(i) for i in range(1, 5)]
        changed = copy.deepcopy(rows)
        for row in changed:
            row.update(is_fraud=True, scenario="APP", case_id="hidden", owner_intent="manipulated")
            row["event_id"] += "-renamed"
            row["source_account_id"] = "another-payer"
            row["target_account_id"] = "another-payee"
        a, state_a, _ = train_sequence_features([stream(rows)])
        b, state_b, _ = train_sequence_features([stream(changed)])
        np.testing.assert_array_equal(a["one"], b["one"])
        self.assertEqual(state_a, state_b)

    def test_accounts_and_streams_do_not_share_personal_history(self):
        rows = [event(1), event(2, source="new-payer", target="new-payee")]
        result, _, _ = train_sequence_features([stream(rows), stream([event(3)], key="other")])
        np.testing.assert_array_equal(result["one"][:, 4:], np.ones((2, 4)))
        np.testing.assert_array_equal(result["other"][:, 4:], np.ones((1, 4)))

    def test_order_changes_surprisal_for_equal_amount_and_interval_aggregates(self):
        training = [event(i + 1, minor=value) for i, value in enumerate([100, 100, 100, 700, 100, 700])]
        _, state, _ = train_sequence_features([stream(training)], event_weight=1)
        first = [event(i + 1, minor=value) for i, value in enumerate([100, 100, 700, 700])]
        second = [event(i + 1, minor=value) for i, value in enumerate([100, 700, 100, 700])]
        self.assertEqual(
            sorted(row["money"]["amount_minor"] for row in first),
            sorted(row["money"]["amount_minor"] for row in second),
        )
        a, b = frozen_sequence_features(first, state), frozen_sequence_features(second, state)
        self.assertGreater(a[-1, 0], b[-1, 0])
        self.assertGreater(a[-1, 2], b[-1, 2])

    def test_empty_stream_and_invalid_time_mask_weight_fail_cleanly(self):
        result, state, _ = train_sequence_features([stream([])])
        self.assertEqual(result["one"].shape, (0, 8))
        self.assertEqual(frozen_sequence_features([], state).shape, (0, 8))
        for invalid in (
            [stream([event(1)], train=[1])],
            [stream([event(2), event(1)])],
            [stream([event(1)]), stream([event(2)])],
        ):
            with self.assertRaises(ValueError):
                train_sequence_features(invalid)
        for weight in (0, -1, float("nan"), True):
            with self.assertRaises(ValueError):
                train_sequence_features([stream([event(1)])], event_weight=weight)


if __name__ == "__main__":
    unittest.main()
