"""Saved failed controls produce measured charts, never a fictional frontier."""

import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts.phase4.event_v2_run import digest, read_json, save_json
from scripts.phase4.receiver_observation_v1 import FEATURE_NAMES
from scripts.phase4.receiver_study_figures import render
from scripts.phase4.receiver_study_report import describe_sources
from scripts.phase4.test_receiver_study_report import matrices


class FiguresTests(unittest.TestCase):
    def test_external_negative_summary_plots_three_and_preserves_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, destination = root / "closed", root / "figures"
            (source / "controls").mkdir(parents=True)
            save_json(
                source / "protocol.json",
                dict(regimes=[dict(name="local"), dict(name="shared_full")], world=dict(roots=[26059981])),
            )
            panels = {
                name + "_maxima": np.array([4.0, 1.0, 2.0, 3.0])
                for name in ("null_source", "null_position", "positive_source", "positive_position")
            }
            np.savez(source / "controls/panels.npz", **panels)
            details = {
                name: dict(observed=4.0, p=0.25, draws=3, passed=name != "null_position")
                for name in ("null_source", "null_position", "positive_source", "positive_position")
            }
            controls = dict(status="failed", panels=details, panels_sha256=digest(source / "controls/panels.npz"))
            save_json(source / "controls/summary.json", controls)
            features, index = matrices()
            for feature, name in enumerate(FEATURE_NAMES):
                if name.startswith("outgoing_") and "_complete_" not in name:
                    features[:, 1, :, :, feature] = 0
            description = describe_sources(features, index)
            for row in description["groups"]:
                for label in ("first", "all"):
                    for window in row[label]["windows"].values():
                        for measurement in window.values():
                            measurement.update(late_arrival_count=0, stale_snapshot_count=0, late_source_count=0)
            report = root / "negative.json"
            save_json(
                report,
                dict(
                    status="blocked_negative_control",
                    fit_attempts=0,
                    controls=controls,
                    source=description,
                    frontier=dict(status="not_run"),
                    inputs={"controls/summary.json": digest(source / "controls/summary.json")},
                ),
            )
            before = {path: digest(path) for path in source.rglob("*") if path.is_file()}
            render(source, destination, report_path=report)
            self.assertEqual(
                {path.name for path in destination.glob("*.png")},
                {
                    "NR05_SOURCE_STUDY_RECOVERY.png",
                    "NR05_SOURCE_STUDY_AVAILABILITY.png",
                    "NR05_SOURCE_STUDY_CONTROLS.png",
                },
            )
            self.assertEqual(before, {path: digest(path) for path in before})
            provenance = read_json(destination / "NR05_SOURCE_STUDY_FIGURES.json")
            self.assertEqual(provenance["plotted_data"]["recovery"]["first_outgoing"], [[None] * 3, [None] * 3])
            self.assertNotIn("frontier", provenance["plotted_data"])
            self.assertEqual(provenance["frontier_status"], "not_run")
            with self.assertRaisesRegex(ValueError, "existing_figure"):
                render(source, destination, report_path=report)
            duplicate = read_json(report)
            duplicate["source"]["groups"].append(duplicate["source"]["groups"][0])
            save_json(report, duplicate)
            with self.assertRaisesRegex(ValueError, "paired_source"):
                render(source, root / "duplicate", report_path=report)
            save_json(report, dict(status="blocked_negative_control", fit_attempts=0, frontier=dict(status="passed")))
            with self.assertRaisesRegex(ValueError, "negative"):
                render(source, root / "rejected", report_path=report)


if __name__ == "__main__":
    unittest.main()
