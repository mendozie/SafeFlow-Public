"""Literal evidence intake examples, not generated research observations."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.phase4.source_bridge_e00 import literal_asof_examples, run_registered_intake, source_readiness


class SourceBridgeReadinessTests(unittest.TestCase):
    def test_catalogue_access_does_not_establish_data_readiness(self):
        checks = {
            "rights": None,
            "version": None,
            "rows": False,
            "keys": None,
            "settlement": None,
            "timing": None,
            "labels": None,
            "coverage": None,
            "entitlement": None,
            "target": False,
        }
        result = source_readiness(checks)
        self.assertEqual(result["dimensions"], checks)
        self.assertEqual(
            result["statuses"],
            [
                "ACCESS_LIMITED",
                "VERSION_UNBOUND",
                "SCHEMA_GAPS",
                "SEMANTIC_GAPS",
                "TIMING_ASSUMPTIONS",
                "LABEL_GAPS",
                "COVERAGE_UNKNOWN",
                "ENTITLEMENT_UNVERIFIED",
                "INAPPLICABLE_TARGET",
            ],
        )
        self.assertFalse(result["source_ready_within_scope"])

    def test_each_missing_proof_keeps_source_closed(self):
        complete = {
            name: True
            for name in (
                "rights",
                "version",
                "rows",
                "keys",
                "settlement",
                "timing",
                "labels",
                "coverage",
                "entitlement",
                "target",
            )
        }
        self.assertTrue(source_readiness(complete)["source_ready_within_scope"])
        for name in complete:
            with self.subTest(dimension=name):
                self.assertFalse(source_readiness(complete | {name: None})["source_ready_within_scope"])
                self.assertFalse(source_readiness(complete | {name: False})["source_ready_within_scope"])

    def test_missing_or_malformed_evidence_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "complete_readiness_dimensions_required"):
            source_readiness({"rights": True})
        values = dict.fromkeys(
            (
                "rights",
                "version",
                "rows",
                "keys",
                "settlement",
                "timing",
                "labels",
                "coverage",
                "entitlement",
                "target",
            ),
            True,
        )
        with self.assertRaisesRegex(ValueError, "boolean_or_unknown_evidence_required"):
            source_readiness(values | {"rights": "confirmed"})

    def test_literal_prefix_and_projection_counterexamples_remain_distinct(self):
        result = literal_asof_examples()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(len(result["examples"]), 14)
        by_name = {row["name"]: row for row in result["examples"]}
        self.assertIsNone(by_name["unknown_source_is_not_zero"]["actual"])
        self.assertEqual(by_name["verified_complete_empty_window_is_zero"]["actual"], 0)
        self.assertEqual(by_name["global_join_key_does_not_bypass_bank_view"]["actual"], "record_source_mismatch")

    def test_registered_intake_cannot_write_beyond_its_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output, outside = root / "new-output", root / "old-source"
            output.mkdir()
            outside.mkdir()
            contract = output / "contract.json"
            contract.write_text(
                json.dumps(
                    {
                        "checked_on": "03-10-2026",
                        "existing_source_rows_obtained": 0,
                        "readiness_dimensions": {
                            name: None
                            for name in (
                                "rights",
                                "version",
                                "rows",
                                "keys",
                                "settlement",
                                "timing",
                                "labels",
                                "coverage",
                                "entitlement",
                                "target",
                            )
                        },
                        "scope_targets": {},
                        "field_groups": [],
                        "missing_contract": [],
                    }
                ),
                encoding="utf-8",
            )
            registry = output / "registration.json"
            registry.write_text(
                json.dumps(
                    {
                        "schema": "source-target-bridge.e00.registration.v1",
                        "fit_budget": 0,
                        "new_worlds": 0,
                        "pinned_inputs": [
                            {
                                "name": "bridge-contract",
                                "path": str(contract),
                                "sha256": hashlib.sha256(contract.read_bytes()).hexdigest(),
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            registry_sha = hashlib.sha256(registry.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ValueError, "registered_output_directory_required"):
                run_registered_intake(registry, registry_sha, outside / "result.json")
            self.assertEqual(list(outside.iterdir()), [])
            result = run_registered_intake(registry, registry_sha, output / "result.json")
            self.assertFalse(result["readiness"]["source_ready_within_scope"])
            saved = (output / "result.json").read_bytes()
            with self.assertRaises(FileExistsError):
                run_registered_intake(registry, registry_sha, output / "result.json")
            self.assertEqual((output / "result.json").read_bytes(), saved)
            with self.assertRaisesRegex(ValueError, "registration_sha256_mismatch"):
                run_registered_intake(registry, "0" * 64, output / "result.json")
            contract.write_text("changed", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "pinned_input_mismatch"):
                run_registered_intake(registry, registry_sha, output / "result.json")
            self.assertEqual((output / "result.json").read_bytes(), saved)
