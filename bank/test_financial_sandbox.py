from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from rest_framework.test import APIClient


@override_settings(SAFEFLOW_FINANCIAL_DEPLOYMENT=None)
class FinancialSandboxTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("sandbox-researcher")
        self.user.groups.add(Group.objects.get_or_create(name="researcher")[0])
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    @override_settings(SAFEFLOW_FINANCIAL_DEPLOYMENT="missing-descriptor.json")
    def test_bad_deployment_is_503_without_creating_a_world(self):
        from bank.models import World

        before = World.objects.count()
        response = self.client.post(
            "/api/financial-sandboxes/",
            {"scenario": "ato", "response_profile": "normal", "idempotency_key": "bad-artifact"},
            format="json",
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(World.objects.count(), before)

    @override_settings(SAFEFLOW_FINANCIAL_DEPLOYMENT="artifacts/financial-policy/b179/deployment.json")
    def test_b179_report_identifies_the_projector_used_to_score_its_steps(self):
        response = self.client.post(
            "/api/financial-sandboxes/",
            {"scenario": "quiet_app", "response_profile": "normal", "idempotency_key": "b179-report"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        report = response.data
        self.assertEqual(report["projector_version"], "financial-prefix179.v1")
        for step in report["steps"]:
            self.assertEqual(step["assessment"]["projector_version"], report["projector_version"])
            self.assertEqual(step["assessment"]["projector_hash"], report["projector_hash"])

    def test_bank_scenario_replay_is_idempotent_and_timeout_frees_money(self):
        body = {"scenario": "credit_pressure", "response_profile": "no_response", "idempotency_key": "demo-1"}
        response = self.client.post("/api/financial-sandboxes/", body, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        report = response.data
        self.assertGreater(report["metrics"]["interventions"], 0)
        self.assertGreater(report["metrics"]["expired"], 0)
        self.assertEqual(report["cash_reserved_minor"], "0")
        again = self.client.post("/api/financial-sandboxes/", body, format="json")
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.data["id"], report["id"])
        self.assertEqual(len(self.client.get("/api/financial-sandboxes/").data), 1)

    def test_saved_native_scores_are_consistent_with_legacy_assessment_fields(self):
        config = dict(
            mode="hybrid",
            strength=4,
            reaction="verify",
            threshold=0.7,
            enable_cash=True,
            quality_status="quality_not_evaluated",
        )
        with (
            patch("bank.financial_sandbox.deployment_policy", return_value=config),
            patch("bank.credit_policy.model_score", return_value=0.125),
        ):
            response = self.client.post(
                "/api/financial-sandboxes/",
                {"scenario": "quiet_app", "response_profile": "all_confirm", "idempotency_key": "native-score"},
                format="json",
            )
        self.assertEqual(response.status_code, 201, response.content)
        assessment = response.data["steps"][-1]["assessment"]
        self.assertEqual(assessment["score"], 0.125)
        self.assertEqual(assessment["model_score"], 0.125)
        self.assertEqual(assessment["model_status"], "ready")
        self.assertFalse(assessment["model_flagged"])
        self.assertEqual(assessment["quality_status"], "quality_not_evaluated")
        saved = self.client.get("/api/financial-sandboxes/").data[0]
        self.assertEqual(saved["steps"][-1]["assessment"], assessment)

        with (
            patch("bank.financial_sandbox.deployment_policy", return_value=config),
            patch("bank.credit_policy.model_score", return_value=0.9),
        ):
            flagged = self.client.post(
                "/api/financial-sandboxes/",
                {"scenario": "quiet_app", "response_profile": "all_confirm", "idempotency_key": "native-flag"},
                format="json",
            )
        self.assertEqual(flagged.status_code, 201, flagged.content)
        self.assertTrue(flagged.data["steps"][-1]["assessment"]["model_flagged"])

    def test_all_six_scenarios_run_and_remain_synthetic(self):
        for scenario in (
            "familiar_transfer",
            "lawful_credit_purchase",
            "credit_pressure",
            "lawful_series",
            "ato",
            "quiet_app",
        ):
            with self.subTest(scenario=scenario):
                r = self.client.post(
                    "/api/financial-sandboxes/",
                    {"scenario": scenario, "response_profile": "all_confirm", "idempotency_key": scenario},
                    format="json",
                )
                self.assertEqual(r.status_code, 201, r.content)
                self.assertTrue(r.data["synthetic"])
                self.assertGreater(r.data["metrics"]["settled"], 0)
                self.assertEqual(r.data["cash_reserved_minor"], "0")

    def test_role_and_unknown_fields_cannot_bypass_observation_boundary(self):
        self.user.groups.clear()
        r = self.client.post(
            "/api/financial-sandboxes/",
            {"scenario": "ato", "response_profile": "normal", "idempotency_key": "bad"},
            format="json",
        )
        self.assertEqual(r.status_code, 403)

    def test_malformed_and_unknown_input_creates_no_world_or_run(self):
        from bank.financial_models import FinancialSandboxRun
        from bank.models import World

        valid = {"scenario": "ato", "response_profile": "normal", "idempotency_key": "invalid"}
        worlds = World.objects.count()
        for body in ([], [valid], {**valid, "hidden_truth": True}, {**valid, "policy": {"action": "allow"}}):
            with self.subTest(body=body):
                response = self.client.post("/api/financial-sandboxes/", body, format="json")
                self.assertEqual(response.status_code, 400, response.content)
                self.assertEqual(World.objects.count(), worlds)
                self.assertEqual(FinancialSandboxRun.objects.count(), 0)
