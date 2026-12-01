"""Denominators, unknown values and conditional conclusions in source reports."""

import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts.phase4.event_v2_run import digest, read_json, save_json
from scripts.phase4.receiver_observation_v1 import FEATURE_NAMES, WINDOWS
from scripts.phase4.receiver_study_report import aggregate_sources, describe_sources, frontier_summary, report_stage
from scripts.phase4.receiver_study_world import source_stage
from scripts.phase4.test_receiver_study_world import regime as source_regime
from scripts.phase4.test_receiver_study_world import world_config


def matrices():
    data = np.full((1, 2, 1, 2, 57), -1, dtype=np.int64)
    for regime in range(2):
        for position in range(2):
            values = {"source_available": 1, "receiver_missing": 0, "onward_available": regime}
            for window, _delta in WINDOWS:
                values[f"unresolved_receiver_count_{window}"] = 0
                values[f"unresolved_sender_count_{window}"] = 0
                for direction in ("incoming", "outgoing"):
                    available = direction == "incoming" or bool(regime)
                    count = (2 + position if regime else position) if direction == "incoming" else 1
                    amount = (30 + 5 * position if regime else 5 * position) if direction == "incoming" else 9
                    for field, value in dict(
                        observed_count=count,
                        observed_minor=amount,
                        distinct_counterparties_lower_bound=count,
                        counterparty_missing_count=0,
                        complete=regime,
                        total_count=count,
                        total_minor=amount,
                        total_distinct_counterparties=count,
                    ).items():
                        if field == "complete":
                            values[f"{direction}_{field}_{window}"] = int(available and bool(regime))
                        else:
                            values[f"{direction}_{field}_{window}"] = (
                                value if available and (regime or not field.startswith("total_")) else None
                            )
            data[0, regime, 0, position] = [-1 if values[name] is None else values[name] for name in FEATURE_NAMES]
    return data, dict(feature_names=list(FEATURE_NAMES), roots=[26059981], regime_names=["local", "shared_full"])


class ReportTests(unittest.TestCase):
    def test_negative_closeout_retains_failed_gate_and_refuses_downstream_or_tamper(self):
        from scripts.phase4 import receiver_study_report as report

        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            (output / "sources").mkdir()
            (output / "controls").mkdir()
            data, index = matrices()
            np.savez(output / "sources/features.npz", features=data)
            save_json(output / "sources/source_index.json", index)
            save_json(
                output / "controls/summary.json",
                dict(
                    status="failed",
                    passed=False,
                    panels={"null_position": dict(p=0.001, passed=False)},
                    input_sha256={
                        "sources/features.npz": digest(output / "sources/features.npz"),
                        "sources/source_index.json": digest(output / "sources/source_index.json"),
                    },
                ),
            )
            save_json(
                output / "sources/availability_counts.json",
                dict(
                    schema="receiver-first-availability-counts.v1",
                    unit="record exposures",
                    groups=[
                        dict(
                            root=index["roots"][0],
                            regime=name,
                            **{
                                label: {
                                    window: {
                                        direction: dict(
                                            late_arrival_count=0, stale_snapshot_count=0, late_source_count=0
                                        )
                                        for direction in ("incoming", "outgoing")
                                    }
                                    for window, _ in WINDOWS
                                }
                                for label in ("first", "all")
                            },
                        )
                        for name in index["regime_names"]
                    ],
                ),
            )
            closure = dict(
                state="controls_failed_frontier_not_started",
                fit_attempts=0,
                frontier_attempts=0,
                report_stage_attempts=0,
                files={
                    path.relative_to(output).as_posix(): dict(sha256=digest(path), bytes=path.stat().st_size)
                    for path in output.rglob("*")
                    if path.is_file()
                },
            )
            save_json(output / "CATALOG_CLOSURE.json", closure)
            result = report.negative_source_summary(output)
            self.assertEqual(result["status"], "blocked_negative_control")
            self.assertEqual(result["frontier"]["status"], "not_run")
            self.assertNotIn("cells", result["frontier"])
            self.assertFalse(result["model_quality_achieved"])
            self.assertEqual(result["source"]["canonical_probes"], 2)
            self.assertEqual(result["controls"]["panels"]["null_position"]["p"], 0.001)
            (output / "frontier").mkdir()
            with self.assertRaisesRegex(ValueError, "downstream"):
                report.negative_source_summary(output)
            (output / "frontier").rmdir()
            save_json(output / "sources/source_index.json", index | dict(roots=[999]))
            with self.assertRaisesRegex(ValueError, "catalog"):
                report.negative_source_summary(output)

    def test_saved_pipeline_preserves_grid_and_rejects_witness_tamper(self):
        protocol = dict(
            world=world_config(),
            regimes=[source_regime("local", scope="local"), source_regime("shared_full")],
            stages=["development", "sources", "controls", "frontier", "report"],
            authored_date="03-10-2026",
            frontier=dict(
                app_fractions=[0.75],
                ato_fractions=[0.75],
                lawful_fractions=[0.005],
                owner_exposures=["concentrated"],
                prevalences=[0.01, 0.05],
            ),
        )
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            source_stage(output, protocol)
            for name in ("controls", "frontier"):
                (output / name).mkdir()
            save_json(output / "controls" / "summary.json", dict(status="passed", technical_fixture=True))
            save_json(
                output / "frontier" / "result.json",
                dict(
                    status="passed",
                    cells=[
                        dict(
                            status=status,
                            regime=name,
                            app_fraction=0.75,
                            ato_fraction=0.75,
                            lawful_fraction=0.005,
                            owner_exposure="concentrated",
                            prevalences=[0.01, 0.05],
                        )
                        for name, status in (("local", "ruled_out"), ("shared_full", "unresolved"))
                    ],
                ),
            )
            for stage in protocol["stages"][:-1]:
                save_json(output / f"resources-{stage}.json", dict(status="succeeded", technical_fixture=True))
            self.assertEqual(report_stage(output, protocol)["status"], "passed")
            result = read_json(output / "report" / "result.json")
            self.assertEqual(result["source"]["canonical_probes"], 2)
            self.assertEqual(result["frontier"]["counts"]["unresolved"], 1)
            self.assertFalse(result["frontier"]["model_quality_achieved"])
            witness = read_json(output / "sources" / "prefix_witnesses.json")
            witness["features_sha256"] = "0" * 64
            save_json(output / "sources" / "prefix_witnesses.json", witness)
            with self.assertRaisesRegex(ValueError, "counterfactual_reference"):
                report_stage(output, protocol)

    def test_literal_recovery_denominators_and_first_probe_are_separate(self):
        data, index = matrices()
        result = describe_sources(data, index)
        local = result["groups"][0]
        full = result["groups"][1]
        self.assertEqual(local["first"]["probes"], 1)
        self.assertEqual(local["all"]["probes"], 2)
        self.assertEqual(local["first"]["windows"]["1h"]["incoming"]["canonical_count"], 2)
        self.assertEqual(local["all"]["windows"]["1h"]["incoming"]["count_recovery"], 1 / 5)
        self.assertEqual(local["first"]["windows"]["1h"]["incoming"]["unknown_total_probes"], 1)
        self.assertEqual(local["first"]["windows"]["1h"]["incoming"]["partial_observed_probes"], 1)
        self.assertEqual(full["all"]["windows"]["1h"]["incoming"]["known_positive_total_probes"], 2)
        self.assertEqual(full["all"]["windows"]["1h"]["incoming"]["count_recovery"], 1)
        self.assertEqual(result["paired_increments"][0]["first"]["incoming_count_1h"], 2)
        self.assertTrue(result["shared_information_recovered"])

    def test_pooled_recovery_uses_support_instead_of_mean_root_percentages(self):
        import copy

        data, index = matrices()
        first = describe_sources(data, index)["groups"][0]
        second = copy.deepcopy(first)
        second["root"] = 999
        for label in ("first", "all"):
            for window in second[label]["windows"].values():
                for measurement in window.values():
                    measurement["canonical_count"] = 1
                    measurement["delivered_count"] = 1
        combined = aggregate_sources(dict(groups=[first, second]))[0]
        self.assertEqual(combined["all"]["windows"]["1h"]["incoming"]["count_recovery"], 2 / 6)
        self.assertEqual(combined["first"]["probes"], 2)

    def test_empty_canonical_denominator_is_unknown_ratio(self):
        data, index = matrices()
        for name in FEATURE_NAMES:
            if name.startswith("incoming_") and not name.startswith("incoming_complete"):
                data[:, :, :, :, FEATURE_NAMES.index(name)] = 0
        for name in FEATURE_NAMES:
            if name.startswith("incoming_total_"):
                data[:, 0, :, :, FEATURE_NAMES.index(name)] = -1
        result = describe_sources(data, index)
        self.assertIsNone(result["groups"][1]["first"]["windows"]["1h"]["incoming"]["count_recovery"])

    def test_malformed_or_unpaired_matrices_fail_explicitly(self):
        data, index = matrices()
        for invalid in (data.astype(float), data[..., :-1], np.full_like(data, -2)):
            with self.subTest(shape=invalid.shape, dtype=invalid.dtype):
                with self.assertRaises(ValueError):
                    describe_sources(invalid, index)
        with self.assertRaises(ValueError):
            describe_sources(data, index | {"regime_names": ["local"]})
        invalid = data.copy()
        invalid[0, 0, 0, 0, FEATURE_NAMES.index("incoming_observed_count_1h")] = 99
        with self.assertRaisesRegex(ValueError, "canonical"):
            describe_sources(invalid, index)

    def test_all_frontier_statuses_remain_conditional_and_unresolved_is_retained(self):
        result = frontier_summary(
            dict(
                status="passed",
                cells=[dict(status="ruled_out"), dict(status="not_ruled_out"), dict(status="unresolved")],
            )
        )
        self.assertEqual(result["cells"], 3)
        self.assertEqual(result["counts"]["unresolved"], 1)
        self.assertFalse(result["model_quality_achieved"])
        self.assertFalse(result["real_bank_feasibility_certified"])
        with self.assertRaises(ValueError):
            frontier_summary(dict(status="passed", cells=[dict(status="success")]))

    def test_report_rejects_duplicate_missing_or_wrong_grid_identity(self):
        protocol = dict(
            regimes=[dict(name="local"), dict(name="shared_full")],
            frontier=dict(
                app_fractions=[0.75],
                ato_fractions=[0.75],
                lawful_fractions=[0.005],
                owner_exposures=["concentrated"],
                prevalences=[0.01, 0.05],
            ),
        )
        cells = [
            dict(
                status="unresolved",
                regime=name,
                app_fraction=0.75,
                ato_fraction=0.75,
                lawful_fraction=0.005,
                owner_exposure="concentrated",
                prevalences=[0.01, 0.05],
            )
            for name in ("local", "shared_full")
        ]
        self.assertEqual(frontier_summary(dict(status="passed", cells=cells), protocol)["cells"], 2)
        for invalid in (
            [cells[0], cells[0]],
            [cells[0], dict(status="unresolved")],
            [cells[0], cells[1] | dict(app_fraction=0.5)],
            [cells[0], cells[1] | dict(prevalences=[0.01])],
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, "frontier_grid"):
                    frontier_summary(dict(status="passed", cells=invalid), protocol)


if __name__ == "__main__":
    unittest.main()
