import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from bank import financial_prefix
from bank.financial_deployment import B0_BYTES, B0_SHA256, B0_THRESHOLD, deployment_policy, model_score
from scripts.phase4.event_policy_projector import FEATURE_NAMES, source_hash
from scripts.phase4.event_prefix_v2 import PREFIX_FEATURE_NAMES


class FinancialDeploymentTests(SimpleTestCase):
    def test_missing_explicit_descriptor_is_not_silent_rules_fallback(self):
        with override_settings(SAFEFLOW_FINANCIAL_DEPLOYMENT="missing-descriptor.json"):
            with self.assertRaisesRegex(ValueError, "financial_deployment_unavailable"):
                deployment_policy()

    def test_validated_descriptor_copies_public_config_and_binds_native_model(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            model = root / "model.ubj"
            model.write_bytes(b"native-model-fixture")
            descriptor = {
                "version": "financial-events.v1",
                "quality_status": "quality_target_not_met",
                "research_only": True,
                "policy": {"mode": "hybrid", "strength": 4, "reaction": "verify", "threshold": 0.7},
                "feature_names": FEATURE_NAMES,
                "projector_sha256": source_hash(),
                "protocol_sha256": "a" * 64,
                "model_file": "model.ubj",
                "model_format": "xgboost_ubj",
                "model_sha256": sha256(model.read_bytes()).hexdigest(),
            }
            path = root / "deployment.json"
            path.write_text(json.dumps(descriptor), encoding="utf-8")
            with override_settings(BASE_DIR=root, SAFEFLOW_FINANCIAL_DEPLOYMENT=path):
                config = deployment_policy()
                self.assertEqual(config["mode"], "hybrid")
                self.assertEqual(config["quality_status"], "quality_target_not_met")
                self.assertEqual(config["artifact"]["path"], "model.ubj")
                self.assertEqual(config["artifact"]["feature_names"], list(FEATURE_NAMES))
                model.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "financial_model_hash_mismatch"):
                    model_score({name: 0 for name in FEATURE_NAMES}, config)
                descriptor["projector_sha256"] = "b" * 64
                path.write_text(json.dumps(descriptor), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "financial_projector_source_mismatch"):
                    deployment_policy()

    def test_model_input_uses_frozen_order_and_explicit_missing_values(self):
        class Predictor:
            def predict_proba(self, matrix):
                import numpy as np

                self.matrix = matrix
                return np.array([[0.25, 0.75]])

        predictor = Predictor()
        config = {"artifact": {"feature_names": ["amount_minor", "device_changed"]}}
        with patch("bank.financial_deployment._validated_model", return_value=predictor):
            self.assertEqual(model_score({"amount_minor": 123, "device_changed": None, "truth": 1}, config), 0.75)
        self.assertEqual(predictor.matrix[0, 0], 123)
        import numpy as np

        self.assertTrue(np.isnan(predictor.matrix[0, 1]))

    def test_prefix179_descriptor_rejects_contract_drift_and_corrupt_bytes(self):
        from copy import deepcopy

        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "model.ubj").write_bytes(b"corrupt-bytes")
            descriptor = {
                "version": financial_prefix.SCHEMA,
                "feature_schema": financial_prefix.SCHEMA,
                "research_only": True,
                "quality_status": "quality_target_not_met",
                "native_support_status": "not_measured",
                "feature_names": list(PREFIX_FEATURE_NAMES),
                "feature_dtype": "float64",
                "missing": "nan",
                "projector_sha256": financial_prefix.source_hash(),
                "source_sha256": financial_prefix.source_hashes(),
                "protocol_sha256": "a" * 64,
                "model_file": "model.ubj",
                "model_format": "xgboost_ubj",
                "model_sha256": B0_SHA256,
                "model_bytes": B0_BYTES,
                "xgboost_version": "3.4.1",
                "numpy_version": "2.5.3",
                "policy": dict(mode="ml", strength=1, reaction="verify", threshold=B0_THRESHOLD),
            }
            cases = [
                ({"feature_schema": "financial-prefix180.v1"}, "invalid_financial_feature_schema"),
                ({"version": "financial-events.v1"}, "invalid_financial_feature_schema"),
                ({"feature_dtype": "float32"}, "invalid_financial_feature_dtype"),
                ({"missing": "zero"}, "invalid_financial_feature_dtype"),
                ({"source_sha256": {}}, "financial_projector_source_mismatch"),
                ({"projector_sha256": "b" * 64}, "financial_projector_source_mismatch"),
                ({"feature_names": list(reversed(PREFIX_FEATURE_NAMES))}, "invalid_financial_feature_order"),
                ({"feature_names": list(PREFIX_FEATURE_NAMES[:-1])}, "invalid_financial_feature_order"),
                ({"model_sha256": "b" * 64}, "financial_B0_artifact_required"),
                ({"model_bytes": 1}, "financial_B0_artifact_required"),
                ({"quality_status": "quality_target_met"}, "invalid_financial_quality_status"),
                ({"native_support_status": "PASS"}, "invalid_financial_quality_status"),
                ({"numpy_version": "0.0"}, "financial_model_runtime_mismatch"),
                ({"xgboost_version": "0.0"}, "financial_model_runtime_mismatch"),
                ({"protocol_sha256": None}, "financial_protocol_hash_required"),
                (
                    {"policy": dict(mode="ml", strength=1, reaction="verify", threshold=0.5)},
                    "financial_B0_policy_required",
                ),
                ({"model_file": str(root.parent / "outside.ubj")}, "financial_model_outside_workspace"),
                ({}, "financial_model_hash_mismatch"),
            ]
            for changes, error in cases:
                with self.subTest(changes=changes):
                    current = {**deepcopy(descriptor), **changes}
                    path = root / "deployment.json"
                    path.write_text(json.dumps(current), encoding="utf-8")
                    with override_settings(BASE_DIR=root, SAFEFLOW_FINANCIAL_DEPLOYMENT=path):
                        with self.assertRaisesRegex(ValueError, error):
                            deployment_policy()

    def test_saved_prefix179_config_rechecks_runtime_before_prediction(self):
        from unittest.mock import MagicMock

        import numpy as np

        predictor = MagicMock()
        predictor.get_booster.return_value.num_features.return_value = 179
        predictor.predict_proba.return_value = np.array([[0.25, 0.75]])
        config = {
            "feature_schema": financial_prefix.SCHEMA,
            "projector_hash": financial_prefix.source_hash(),
            "source_sha256": financial_prefix.source_hashes(),
            "threshold": B0_THRESHOLD,
            "numpy_version": "2.5.3",
            "xgboost_version": "3.4.1",
            "artifact": {"feature_names": list(PREFIX_FEATURE_NAMES), "sha256": B0_SHA256},
        }
        with patch("bank.financial_deployment._validated_model", return_value=predictor):
            with patch("importlib.metadata.version", return_value="incompatible"):
                with self.assertRaisesRegex(ValueError, "financial_model_runtime_mismatch"):
                    model_score(dict.fromkeys(PREFIX_FEATURE_NAMES, 0), config)
        predictor.predict_proba.assert_not_called()
