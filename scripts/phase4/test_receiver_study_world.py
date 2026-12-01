"""Literal and metamorphic checks of the public source-study ledger."""

import copy
import tempfile
import unittest
from datetime import timezone
from pathlib import Path

import numpy as np

from scripts.phase4.receiver_observation_v1 import FEATURE_NAMES, project_receiver_observations
from scripts.phase4.receiver_study_world import (
    availability_counts,
    development_checks,
    make_component,
    project_component,
    public_prefix,
    source_stage,
    source_view,
    validate_ledger,
)


def regime(name="full", **changes):
    return (
        dict(
            name=name,
            scope="shared",
            coverage=1.0,
            lag_seconds=0,
            loss=0.0,
            unknown=0.0,
            stale_seconds=0,
            history_days=31,
        )
        | changes
    )


def fixture():
    accounts = [
        dict(account_id=x, owner_id=f"person-{x}", bank_id="b0", opening_minor=100 if x in "opq" else 0)
        for x in ("o", "p", "q", "r", "s")
    ]
    transfers = []
    for i, (sender, receiver, amount, minute) in enumerate((("p", "r", 10, 20), ("q", "r", 20, 30), ("r", "s", 9, 40))):
        transfers.append(
            dict(
                event_id=f"e{i}",
                instruction_id=f"past{i}",
                sender_account_id=sender,
                receiver_account_id=receiver,
                amount_minor=amount,
                occurred_at=f"2026-11-01T11:{minute}:00+00:00",
                neutral_order=i,
                loss_uniform=0.3,
                unknown_uniform=0.7,
                unknown_endpoint="receiver",
            )
        )
    return dict(
        component_id="component",
        family_index=0,
        owner_account_id="o",
        receiver_account_id="r",
        observing_bank_id="b0",
        account_registry=accounts,
        transfers=transfers,
        probes=[dict(instruction_id="current", at="2026-11-01T12:00:00+00:00", neutral_order=99, amount_minor=5)],
        coverage_from="2026-10-01T12:00:00+00:00",
        coverage_uniform=0.4,
    )


def world_config():
    return dict(
        roots=[26059902],
        families=["ordinary"],
        components_per_family=1,
        probes_per_component=2,
        history_days=31,
        settlement_cap=512,
        base_at="2026-11-01T12:00:00+00:00",
        probe_step_seconds=60,
        settlement_delay_seconds=1,
        amount_minor_min=8,
        amount_minor_max=12,
        opening_sender_minor=1000,
        cadence_jitter_seconds=20,
        profiles=[
            dict(
                name="ordinary",
                receipt_offsets_seconds=[-1800, -1200],
                counterparties=2,
                onward_fraction_per_mille=0,
                onward_offset_seconds=-600,
            )
        ],
    )


class WorldTests(unittest.TestCase):
    def test_first_availability_stale_snapshot_and_late_source_counts_are_distinct(self):
        component = fixture()
        for condition, expected in (
            (regime("lag", lag_seconds=7200), (2, 0, 0)),
            (regime("stale", stale_seconds=1800), (0, 1, 0)),
            (regime("late", scope="late"), (0, 0, 2)),
            (regime("absent", scope="none"), (0, 0, 0)),
        ):
            with self.subTest(condition=condition["name"]):
                records, source, cutoff, metadata = source_view(component, condition, 0)
                values = availability_counts(component, 0, records, source, cutoff, metadata)
                row = values["1h"]["incoming"]
                self.assertEqual(tuple(row.values()), expected)

    def test_expired_receipt_does_not_renumber_an_immutable_source_record(self):
        component = fixture()
        old = copy.deepcopy(component["transfers"][0])
        old.update(
            event_id="expired",
            instruction_id="old-i",
            amount_minor=7,
            occurred_at="2026-10-31T12:00:20+00:00",
            neutral_order=80,
        )
        component["transfers"].append(old)
        component["probes"].append(
            dict(instruction_id="next-i", at="2026-11-01T12:01:00+00:00", neutral_order=100, amount_minor=5)
        )
        condition = regime("retention", history_days=1, stale_seconds=1800)
        before, _, _, _ = source_view(component, condition, 0)
        after, _, _, _ = source_view(component, condition, 1)
        self.assertIn("expired", [row.event_id for row in before])
        self.assertNotIn("expired", [row.event_id for row in after])
        self.assertEqual(
            next(row for row in before if row.event_id == "e0"), next(row for row in after if row.event_id == "e0")
        )

    def test_limited_history_does_not_return_older_optional_rows(self):
        component = fixture()
        old = copy.deepcopy(component["transfers"][0])
        old.update(
            event_id="old",
            instruction_id="old-i",
            amount_minor=5,
            occurred_at="2026-10-30T12:00:00+00:00",
            neutral_order=90,
        )
        component["transfers"].append(old)
        records, _source, _cutoff, _metadata = source_view(
            component, regime("stale", stale_seconds=1800, history_days=1), 0
        )
        self.assertNotIn("old", [row.event_id for row in records])

    def test_every_future_probe_is_native_and_duplicate_probe_cannot_move_cutoff(self):
        class PrivateProbe(str):
            def __eq__(self, other):
                return str(other) in ("current", "later")

            def __hash__(self):
                return hash("current")

        for identifier, error in ((PrivateProbe("later"), "native_identifier"), ("current", "duplicate_probe")):
            with self.subTest(identifier=type(identifier).__name__):
                component = fixture()
                row = copy.deepcopy(component["transfers"][0])
                row.update(
                    event_id="same-time",
                    instruction_id="another",
                    amount_minor=7,
                    occurred_at="2026-11-01T12:00:00+00:00",
                    neutral_order=100,
                )
                component["transfers"].append(row)
                component["probes"].append(
                    dict(instruction_id=identifier, at="2026-11-01T12:01:00+00:00", neutral_order=101, amount_minor=5)
                )
                with self.assertRaisesRegex(ValueError, error):
                    project_component(component, regime(), 0)

    def test_witness_uses_only_normalized_public_fields(self):
        left, right = fixture(), fixture()
        left["account_registry"][0]["fraud_private"] = False
        right["account_registry"][0]["fraud_private"] = True
        left["probes"][0]["fraud_private"] = False
        right["probes"][0]["fraud_private"] = True
        right["probes"][0]["at"] = "2026-11-01T15:00:00+03:00"
        right["account_registry"].reverse()
        self.assertEqual(public_prefix(left, regime(), 0), public_prefix(right, regime(), 0))

    def test_bank_account_page_does_not_receive_foreign_unrelated_edge(self):
        component = fixture()
        for account in component["account_registry"]:
            if account["account_id"] in ("p", "q"):
                account["bank_id"] = "b1"
        row = copy.deepcopy(component["transfers"][0])
        row.update(
            event_id="foreign-edge",
            instruction_id="foreign-instruction",
            sender_account_id="p",
            receiver_account_id="q",
            amount_minor=1,
            occurred_at="2026-11-01T11:50:00+00:00",
            neutral_order=90,
        )
        component["transfers"].append(row)
        records, _source, _cutoff, _metadata = source_view(component, regime("bank", scope="bank"), 0)
        self.assertNotIn("foreign-edge", [item.event_id for item in records])

    def test_ambiguous_funding_tie_is_rejected_in_both_input_orders(self):
        component = fixture()
        component["transfers"] = [component["transfers"][0], component["transfers"][2]]
        for row in component["transfers"]:
            row.update(occurred_at="2026-11-01T11:20:00+00:00", neutral_order=0)
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                if reverse:
                    component["transfers"].reverse()
                with self.assertRaisesRegex(ValueError, "ambiguous_settlement_order"):
                    validate_ledger(component)

    def test_adapter_rejects_private_identifier_before_scope_can_hide_it(self):
        class PrivateIdentifier(str):
            def __eq__(self, _other):
                return False

            __hash__ = str.__hash__

        component = fixture()
        component["transfers"][0]["sender_account_id"] = PrivateIdentifier("p")
        with self.assertRaisesRegex(ValueError, "native_identifier"):
            project_component(component, regime("local", scope="local"), 0)

    def test_literal_shared_history_recovers_peer_receipts_and_funded_onward(self):
        component = fixture()
        self.assertEqual(validate_ledger(component)["final_total_minor"], 300)
        full = project_component(component, regime(), 0)
        local = project_component(component, regime("local", scope="local"), 0)
        self.assertEqual(full["incoming_total_count_1h"], 2)
        self.assertEqual(full["incoming_total_minor_1h"], 30)
        self.assertEqual(full["incoming_total_distinct_counterparties_1h"], 2)
        self.assertEqual(full["outgoing_total_minor_1h"], 9)
        self.assertEqual(local["incoming_observed_count_1h"], 0)
        self.assertIsNone(local["incoming_total_count_1h"])
        self.assertIsNone(local["outgoing_observed_count_1h"])

    def test_funding_conservation_and_unique_public_ledger_are_checked(self):
        component = fixture()
        component["transfers"][2]["amount_minor"] = 500
        with self.assertRaisesRegex(ValueError, "insufficient"):
            validate_ledger(component)
        component = fixture()
        component["transfers"][1]["event_id"] = "e0"
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate_ledger(component)

    def test_lag_first_availability_and_late_placebo_cannot_be_past(self):
        component = fixture()
        delayed = project_component(component, regime("lag", lag_seconds=7200), 0)
        self.assertEqual(delayed["incoming_observed_count_1h"], 0)
        self.assertIsNone(delayed["incoming_total_count_1h"])
        late = project_component(component, regime("late", scope="late"), 0)
        absent = project_component(component, regime("none", scope="none"), 0)
        self.assertEqual(late, absent)
        self.assertEqual(late["source_available"], 0)

    def test_unknown_is_not_repaired_and_stale_is_not_complete(self):
        component = fixture()
        component["transfers"][0]["unknown_uniform"] = 0.05
        unknown = project_component(component, regime("unknown", unknown=0.1), 0)
        self.assertEqual(unknown["incoming_observed_count_1h"], 1)
        self.assertEqual(unknown["unresolved_receiver_count_1h"], 1)
        self.assertIsNone(unknown["incoming_total_count_1h"])
        stale = project_component(component, regime("stale", stale_seconds=1800, history_days=1), 0)
        self.assertEqual(stale["incoming_complete_1h"], 0)
        self.assertEqual(stale["incoming_complete_30d"], 0)
        empty = fixture()
        empty["transfers"] = []
        self.assertEqual(project_component(empty, regime(), 0)["incoming_total_minor_30d"], 0)

    def test_coverage_is_nested_and_future_current_and_input_order_do_not_leak(self):
        component = fixture()
        self.assertEqual(
            project_component(component, regime("c25", coverage=0.25), 0),
            project_component(component, regime("local", scope="local"), 0),
        )
        self.assertEqual(
            project_component(component, regime("c50", coverage=0.5), 0), project_component(component, regime(), 0)
        )
        expected = project_component(component, regime(), 0)
        future = copy.deepcopy(component["transfers"][0])
        future.update(event_id="future", instruction_id="current", occurred_at="2026-11-01T12:00:01+00:00")
        component["transfers"].append(future)
        component["transfers"].reverse()
        self.assertEqual(project_component(component, regime(), 0), expected)

    def test_rename_and_equivalent_timezone_preserve_real_projection(self):
        component = fixture()
        expected = project_component(component, regime(), 0)
        renamed = copy.deepcopy(component)
        for row in renamed["account_registry"]:
            row["account_id"] = "rename-" + row["account_id"]
        for key in ("owner_account_id", "receiver_account_id"):
            renamed[key] = "rename-" + renamed[key]
        for row in renamed["transfers"]:
            for key in ("sender_account_id", "receiver_account_id"):
                row[key] = "rename-" + row[key]
            row["occurred_at"] = row["occurred_at"].replace("11:", "14:").replace("+00:00", "+03:00")
        renamed["probes"][0]["at"] = "2026-11-01T15:00:00+03:00"
        self.assertEqual(project_component(renamed, regime(), 0), expected)
        rows, source, cutoff, _metadata = source_view(renamed, regime(), 0)
        self.assertIs(cutoff.at.tzinfo, timezone.utc)
        self.assertEqual(
            project_receiver_observations(
                rows,
                receiver_account_id=renamed["receiver_account_id"],
                candidate_instruction_id="current",
                cutoff=cutoff,
                source=source,
            ),
            expected,
        )

    def test_generated_small_component_is_deterministic_public_and_bounded(self):
        config = world_config()
        a = make_component(26059902, 0, 0, config)
        b = make_component(26059902, 0, 0, config)
        self.assertEqual(a, b)
        self.assertNotIn("truth", a)
        self.assertEqual(len(a["transfers"]), 4)
        self.assertEqual(project_component(a, regime("local", scope="local"), 0)["incoming_observed_count_1h"], 0)
        self.assertEqual(project_component(a, regime(), 0)["incoming_observed_count_1h"], 2)
        self.assertEqual(project_component(a, regime("local", scope="local"), 1)["incoming_observed_count_1h"], 1)
        self.assertEqual(validate_ledger(a)["settlements"], 4)
        with self.assertRaisesRegex(ValueError, "cap"):
            make_component(26059902, 0, 0, config | {"settlement_cap": 1})

    def test_small_source_stage_saves_numeric_matrix_and_counterfactual_references(self):
        protocol = dict(world=world_config(), regimes=[regime("local", scope="local"), regime()])
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary)
            self.assertEqual(source_stage(target, protocol)["status"], "passed")
            with np.load(target / "sources" / "features.npz", allow_pickle=False) as saved:
                matrix = saved["features"]
                self.assertEqual(matrix.shape, (1, 2, 1, 2, len(FEATURE_NAMES)))
                self.assertEqual(matrix.dtype, np.dtype("int64"))
                self.assertTrue((matrix >= -1).all())
            self.assertTrue((target / "sources" / "prefix_witnesses.json").is_file())
        self.assertEqual(development_checks(protocol)["status"], "passed")


if __name__ == "__main__":
    unittest.main()
