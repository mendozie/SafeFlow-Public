import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from uuid import UUID

from django.test import SimpleTestCase
from rest_framework.test import APIClient

from bank.b179_explanation import explain_payment
from scripts.phase4.event_prefix_v2 import PREFIX_FEATURE_NAMES


class ExplanationAccessTests(SimpleTestCase):
    def test_anonymous_cannot_probe_an_archive_explanation(self):
        path = f"/api/analyst/payments/{UUID(int=1)}/explanation/"
        self.assertEqual(APIClient().get(path).status_code, 403)

    def test_rules_only_does_not_need_an_artifact_or_snapshot(self):
        result = explain_payment(UUID(int=1), {"detector": "financial-rules.v1"})
        self.assertEqual(result["reason"], "rules_only")
        self.assertNotIn("contributions", result)

    def test_legacy_payment_without_assessment(self):
        self.assertEqual(explain_payment(UUID(int=1), None)["reason"], "not_b179")

    def test_standard_transfer_with_an_inactive_model_has_only_rule_results(self):
        saved = {"artifact_id": None, "model_status": "not_active", "model_score": None, "rules": {"flagged": False}}
        self.assertEqual(explain_payment(UUID(int=1), saved)["reason"], "rules_only")
        self.assertEqual(explain_payment(UUID(int=1), {**saved, "model_status": "unavailable"})["reason"], "not_b179")


@skipUnless(os.environ.get("SAFEFLOW_B179_EXPLANATION_PACKET"), "requires the owned B179 support packet and model")
class ArchivedExplanationTests(SimpleTestCase):
    def setUp(self):
        packet = json.loads(Path(os.environ["SAFEFLOW_B179_EXPLANATION_PACKET"]).read_text(encoding="utf-8"))
        self.rows = {row["task_id"]: row for row in packet["rows"]}
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.enterContext(self.settings(SAFEFLOW_EXPLANATION_DIR=temporary.name))

    def explain(self, task):
        row = self.rows[task]
        return explain_payment(row["payment_id"], row["assessment"])

    def test_exact_decomposition_of_different_scores_and_identical_observations(self):
        import math

        decompositions = {}
        for task in ("L5:1", "T1:1", "L3:1", "A1:1"):
            result = self.explain(task)
            self.assertEqual(result["status"], "available", result)
            self.assertEqual(set(result["contributions"]), set(PREFIX_FEATURE_NAMES))
            self.assertEqual(len(result["contributions"]), 179)
            self.assertAlmostEqual(
                math.fsum([result["base_value"], *result["contributions"].values()]), result["raw_margin"], delta=5e-5
            )
            saved_score = self.rows[task]["assessment"]["model_score"]
            self.assertAlmostEqual(1 / (1 + math.exp(-result["raw_margin"])), saved_score, delta=2e-7)
            decompositions[task] = result
        self.assertEqual(decompositions["L3:1"]["contributions"], decompositions["A1:1"]["contributions"])
        self.assertLess(decompositions["L5:1"]["raw_margin"], decompositions["T1:1"]["raw_margin"])

    def test_read_only_mode_serves_a_verified_result_and_rejects_changed_evidence(self):
        from unittest.mock import patch

        result = self.explain("A1:1")
        with (
            self.settings(SAFEFLOW_EXECUTION_MODE="rules_engineering"),
            patch("bank.b179_explanation._load_model", side_effect=AssertionError("read-only view loaded model")),
        ):
            self.assertEqual(self.explain("A1:1"), result)
            self.assertEqual(self.explain("T1:1")["reason"], "not_prepared")
            row = self.rows["A1:1"]["assessment"]
            row["model_score"] = row["score"] = 0.7
            self.assertEqual(self.explain("A1:1")["reason"], "score_mismatch")

    def test_missing_modified_or_unrelated_evidence_has_no_attribution(self):
        from copy import deepcopy

        row = self.rows["T1:1"]
        for label in (
            "missing_snapshot",
            "snapshot_mismatch",
            "feature_mismatch",
            "missing_artifact",
            "score_mismatch",
        ):
            with self.subTest(reason=label):
                assessment = deepcopy(row["assessment"])
                if label == "missing_snapshot":
                    del assessment["input_snapshot"]
                elif label == "snapshot_mismatch":
                    assessment["input_snapshot"]["candidate"]["available_minor"] += 1
                elif label == "feature_mismatch":
                    assessment["features"]["amount_minor"] += 1
                elif label == "missing_artifact":
                    assessment["policy_config"]["artifact"]["path"] = ".local/absent-owned-fixture.ubj"
                elif label == "score_mismatch":
                    assessment["model_score"] = assessment["score"] = 0.5
                response = explain_payment(row["payment_id"], assessment)
                self.assertEqual(response["reason"], label)
                self.assertNotIn("contributions", response)

    def test_saved_read_verifies_model_bytes_after_copy_or_same_timestamp_replacement(self):
        import shutil

        from django.conf import settings

        row = self.rows["L5:1"]
        expected = self.explain("L5:1")
        relative = Path(row["assessment"]["policy_config"]["artifact"]["path"])
        original = settings.BASE_DIR / relative
        with TemporaryDirectory() as clone, self.settings(BASE_DIR=Path(clone), SAFEFLOW_EXECUTION_MODE="saved_read"):
            copy = Path(clone) / relative
            copy.parent.mkdir(parents=True)
            shutil.copyfile(original, copy)
            timestamp = original.stat().st_mtime_ns + 10_000_000_000
            os.utime(copy, ns=(timestamp, timestamp))
            self.assertEqual(self.explain("L5:1"), expected)
            with copy.open("r+b") as stream:
                first = stream.read(1)[0]
                stream.seek(0)
                stream.write(bytes([first ^ 1]))
            original_time = original.stat().st_mtime_ns
            os.utime(copy, ns=(original_time, original_time))
            self.assertEqual(self.explain("L5:1")["reason"], "missing_artifact")
