"""Public API checks for durable laboratory evaluation jobs."""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from rest_framework.test import APIClient

from bank.models import LabSandboxRun, ReplayRun


class LabSandboxLifecycleTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("sandbox-lifecycle")
        self.user.groups.add(Group.objects.create(name="researcher"))
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        response = self.client.post(
            "/api/lab/generation/probe/", {"idempotency_key": "source", "config": {"n": 30}}, format="json"
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.run_id = response.data["id"]
        self.url = f"/api/lab/runs/{self.run_id}/sandbox/"

    def test_submission_is_queued_and_same_key_replays_without_recomputation(self):
        body = {"idempotency_key": "same", "basis": "rules"}
        first = self.client.post(self.url, body, format="json")
        self.assertEqual(first.status_code, 202, first.content)
        self.assertEqual(first.data["state"], "queued")
        self.assertIsNone(first.data["result"])
        self.assertIsNone(first.data["resource_usage"])
        self.assertIsNone(first.data["started_at"])
        again = self.client.post(self.url, body, format="json")
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.data["id"], first.data["id"])
        self.assertEqual(LabSandboxRun.objects.count(), 1)
        self.assertEqual(
            self.client.post(self.url, body | {"rules": {"amount_threshold_rub": 10}}, format="json").status_code,
            409,
        )

    def test_cancel_and_retry_keep_original_history(self):
        first = self.client.post(self.url, {"idempotency_key": "first", "basis": "rules"}, format="json")
        sandbox_id = first.data["id"]
        cancel = self.client.post(f"/api/lab/sandbox/{sandbox_id}/cancel/", {}, format="json")
        self.assertEqual(cancel.status_code, 200, cancel.content)
        self.assertEqual(cancel.data["state"], "cancelled")
        self.assertEqual(
            self.client.post(f"/api/lab/sandbox/{sandbox_id}/cancel/", {}, format="json").data["state"],
            "cancelled",
        )
        retry = self.client.post(f"/api/lab/sandbox/{sandbox_id}/retry/", {"idempotency_key": "second"}, format="json")
        self.assertEqual(retry.status_code, 202, retry.content)
        self.assertEqual(retry.data["retry_of"], sandbox_id)
        self.assertEqual(retry.data["state"], "queued")
        self.assertEqual(LabSandboxRun.objects.count(), 2)
        repeated = self.client.post(
            f"/api/lab/sandbox/{sandbox_id}/retry/", {"idempotency_key": "second"}, format="json"
        )
        self.assertEqual(repeated.status_code, 200, repeated.content)
        self.assertEqual(repeated.data["id"], retry.data["id"])
        self.assertEqual(self.client.get(f"/api/lab/sandbox/{sandbox_id}/").data["state"], "cancelled")

    def test_final_source_is_rejected_before_any_job_or_record(self):
        run = ReplayRun.objects.get(pk=self.run_id)
        run.manifest["data_role"] = "final_test"
        run.save(update_fields=["manifest"])
        response = self.client.post(self.url, {"idempotency_key": "blocked", "basis": "rules"}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(LabSandboxRun.objects.count(), 0)

    def test_worker_publishes_result_once_with_actual_resource_measurements(self):
        from bank.lab_sandbox_service import execute_sandbox

        created = self.client.post(self.url, {"idempotency_key": "work", "basis": "rules"}, format="json")
        sandbox_id = created.data["id"]
        execute_sandbox(sandbox_id)
        result = self.client.get(f"/api/lab/sandbox/{sandbox_id}/")
        self.assertEqual(result.data["state"], "succeeded")
        self.assertEqual(result.data["resource_usage"]["rows_evaluated"], 30)
        self.assertGreaterEqual(result.data["resource_usage"]["elapsed_ms"], 0)
        self.assertEqual(result.data["result"]["original"]["counts"]["tp"], 1)
        execute_sandbox(sandbox_id)
        self.assertEqual(self.client.get(f"/api/lab/sandbox/{sandbox_id}/").data, result.data)

    def test_cancel_during_compute_fences_late_result(self):
        from bank.lab_analysis import sandbox_data
        from bank.lab_sandbox_service import execute_sandbox

        created = self.client.post(self.url, {"idempotency_key": "cancel-running", "basis": "rules"}, format="json")
        sandbox_id = created.data["id"]

        def cancel_then_finish(*args, **kwargs):
            response = self.client.post(f"/api/lab/sandbox/{sandbox_id}/cancel/", {}, format="json")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["state"], "cancelled")
            return sandbox_data(*args, **kwargs)

        with patch("bank.lab_sandbox_service.sandbox_data", side_effect=cancel_then_finish):
            execute_sandbox(sandbox_id)
        after = self.client.get(f"/api/lab/sandbox/{sandbox_id}/").data
        self.assertEqual(after["state"], "cancelled")
        self.assertIsNone(after["result"])
        execute_sandbox(sandbox_id)
        self.assertEqual(self.client.get(f"/api/lab/sandbox/{sandbox_id}/").data["state"], "cancelled")

    def test_source_change_during_compute_fences_late_result(self):
        from bank.lab_analysis import sandbox_data
        from bank.lab_sandbox_service import execute_sandbox

        created = self.client.post(self.url, {"idempotency_key": "change-running", "basis": "rules"}, format="json")
        sandbox_id = created.data["id"]

        def change_then_finish(*args, **kwargs):
            result = sandbox_data(*args, **kwargs)
            run = ReplayRun.objects.get(pk=self.run_id)
            truth = run.replaytruth
            truth.rows[0]["is_fraud"] = not truth.rows[0]["is_fraud"]
            truth.save(update_fields=["rows"])
            return result

        with patch("bank.lab_sandbox_service.sandbox_data", side_effect=change_then_finish):
            execute_sandbox(sandbox_id)
        after = self.client.get(f"/api/lab/sandbox/{sandbox_id}/").data
        self.assertEqual(after["state"], "failed")
        self.assertEqual(after["error"], "truth_hash_mismatch")
        self.assertIsNone(after["result"])

    def test_changed_source_fails_queued_job_and_refuses_retry(self):
        from bank.lab_sandbox_service import execute_sandbox

        created = self.client.post(self.url, {"idempotency_key": "source-change", "basis": "rules"}, format="json")
        sandbox_id = created.data["id"]
        run = ReplayRun.objects.get(pk=self.run_id)
        truth = run.replaytruth
        truth.rows[0]["is_fraud"] = not truth.rows[0]["is_fraud"]
        truth.save(update_fields=["rows"])
        execute_sandbox(sandbox_id)
        after = self.client.get(f"/api/lab/sandbox/{sandbox_id}/").data
        self.assertEqual(after["state"], "failed")
        self.assertEqual(after["error"], "truth_hash_mismatch")
        self.assertEqual(
            self.client.post(
                f"/api/lab/sandbox/{sandbox_id}/retry/", {"idempotency_key": "new"}, format="json"
            ).status_code,
            409,
        )
        self.assertEqual(LabSandboxRun.objects.count(), 1)

    def test_changed_source_config_is_also_detected_before_compute(self):
        from bank.lab_sandbox_service import execute_sandbox

        created = self.client.post(self.url, {"idempotency_key": "config-change", "basis": "rules"}, format="json")
        run = ReplayRun.objects.get(pk=self.run_id)
        run.config["artifact_id"] = "different-artifact"
        run.save(update_fields=["config"])
        execute_sandbox(created.data["id"])
        result = self.client.get(f"/api/lab/sandbox/{created.data['id']}/").data
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["error"], "sandbox_source_changed")

    def test_malformed_signal_shape_is_rejected_before_writing(self):
        response = self.client.post(
            self.url,
            {"idempotency_key": "malformed", "basis": "rules", "hidden_signals": [{}]},
            format="json",
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(LabSandboxRun.objects.count(), 0)

    def test_running_record_can_be_reclaimed_after_worker_restart(self):
        from uuid import uuid4

        from django.utils import timezone

        from bank.lab_sandbox_service import execute_sandbox

        created = self.client.post(self.url, {"idempotency_key": "stalled", "basis": "rules"}, format="json")
        record = LabSandboxRun.objects.get(pk=created.data["id"])
        record.state = "running"
        record.execution_token = uuid4()
        record.started_at = timezone.now()
        original_started_at = record.started_at
        record.save(update_fields=["state", "execution_token", "started_at"])
        execute_sandbox(str(record.pk))
        after = self.client.get(f"/api/lab/sandbox/{record.pk}/").data
        self.assertEqual(after["state"], "succeeded")
        self.assertEqual(after["started_at"], original_started_at)

    def test_foreign_researcher_cannot_cancel_or_retry_saved_work(self):
        created = self.client.post(self.url, {"idempotency_key": "owner", "basis": "rules"}, format="json")
        sandbox_id = created.data["id"]
        other = get_user_model().objects.create_user("other-researcher")
        other.groups.add(Group.objects.get(name="researcher"))
        self.client.force_authenticate(other)
        self.assertEqual(self.client.get(f"/api/lab/sandbox/{sandbox_id}/").status_code, 404)
        self.assertEqual(self.client.post(f"/api/lab/sandbox/{sandbox_id}/cancel/", {}, format="json").status_code, 404)
        self.assertEqual(
            self.client.post(
                f"/api/lab/sandbox/{sandbox_id}/retry/", {"idempotency_key": "foreign"}, format="json"
            ).status_code,
            404,
        )
