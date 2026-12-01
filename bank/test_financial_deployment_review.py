"""Regression cases established by the independent native integration review."""

import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from bank.financial_deployment import deployment_policy
from bank.models import World
from scripts.phase4.event_policy_projector import FEATURE_NAMES, source_hash


def descriptor(root, **changes):
    model = root / "model.ubj"
    model.write_bytes(b"native-model-fixture")
    result = {
        "version": "financial-events.v1",
        "quality_status": "quality_not_evaluated",
        "research_only": True,
        "policy": {"mode": "hybrid", "strength": 4, "reaction": "verify", "threshold": 0.7},
        "feature_names": list(FEATURE_NAMES),
        "projector_sha256": source_hash(),
        "protocol_sha256": "a" * 64,
        "model_file": "model.ubj",
        "model_format": "xgboost_ubj",
        "model_sha256": sha256(model.read_bytes()).hexdigest(),
        "xgboost_version": "3.4.1",
        **changes,
    }
    path = root / "deployment.json"
    path.write_text(json.dumps(result), encoding="utf-8")
    return path


class FinancialDeploymentReviewTests(SimpleTestCase):
    def reject(self, **changes):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = descriptor(root, **changes)
            with override_settings(BASE_DIR=root, SAFEFLOW_FINANCIAL_DEPLOYMENT=path):
                with self.assertRaises(ValueError):
                    deployment_policy()

    def test_reordered_full_schema_is_rejected_before_positional_native_scoring(self):
        self.reject(feature_names=list(reversed(FEATURE_NAMES)))

    def test_truncated_schema_is_rejected_before_native_scoring(self):
        self.reject(feature_names=list(FEATURE_NAMES[:-1]))

    def test_non_string_feature_name_is_controlled_deployment_failure(self):
        self.reject(feature_names=[{}])

    def test_numeric_model_path_is_controlled_deployment_failure(self):
        self.reject(model_file=123)


class FinancialDeploymentReviewApiTests(TestCase):
    def test_malformed_descriptor_is_503_and_leaves_no_world(self):
        user = get_user_model().objects.create_user("native-review-researcher")
        user.groups.add(Group.objects.get_or_create(name="researcher")[0])
        client = APIClient(raise_request_exception=False)
        client.force_authenticate(user)
        before = World.objects.count()
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = descriptor(root, feature_names=[{}])
            with override_settings(BASE_DIR=root, SAFEFLOW_FINANCIAL_DEPLOYMENT=path):
                response = client.post(
                    "/api/financial-sandboxes/",
                    {"scenario": "ato", "response_profile": "normal", "idempotency_key": "malformed-native"},
                    format="json",
                )
        self.assertEqual(World.objects.count(), before)
        self.assertEqual(response.status_code, 503)
