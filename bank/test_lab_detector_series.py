from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient


class DetectorSeriesTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("series-owner")
        self.user.groups.add(Group.objects.create(name="researcher"))
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.run = self.client.post(
            "/api/lab/generation/probe/", {"idempotency_key": "data", "config": {"n": 30}}, format="json"
        ).data["id"]

    def completed_records(self, response):
        from bank.lab_sandbox_service import execute_sandbox

        self.assertEqual(response.status_code, 202, response.content)
        self.assertTrue(all(row["state"] == "queued" for row in response.data["records"]))
        for record in response.data["records"]:
            execute_sandbox(record["id"])
        return [self.client.get(f"/api/lab/sandbox/{record['id']}/").data for record in response.data["records"]]

    def test_same_data_detector_series_saves_every_variant_and_replays_same_identity(self):
        body = {
            "idempotency_key": "detector-series",
            "run_ids": [self.run],
            "parameter": "amount_threshold_rub",
            "values": [1000, 10000],
            "basis": "rules",
        }
        result = self.client.post("/api/lab/detector-series/", body, format="json")
        self.assertEqual(result.status_code, 202, result.content)
        self.assertEqual(len(result.data["records"]), 2)
        self.assertTrue(all(row["state"] == "succeeded" for row in self.completed_records(result)))
        self.assertEqual(
            {row["config"]["rules"]["amount_threshold_rub"] for row in result.data["records"]}, {1000, 10000}
        )
        again = self.client.post("/api/lab/detector-series/", body, format="json")
        self.assertEqual(again.status_code, 200)
        self.assertEqual([row["id"] for row in result.data["records"]], [row["id"] for row in again.data["records"]])
        history = self.client.get("/api/lab/detector-series/").data
        self.assertEqual(len(history["records"]), 2)

    def test_series_refuses_final_data_and_foreign_source_before_writing(self):
        from bank.models import LabSandboxRun, ReplayRun

        run = ReplayRun.objects.get(pk=self.run)
        run.manifest["purpose"] = "final_test"
        run.save(update_fields=["manifest"])
        body = {
            "idempotency_key": "blocked",
            "run_ids": [self.run],
            "parameter": "amount_threshold_rub",
            "values": [1000, 10000],
            "basis": "rules",
        }
        response = self.client.post("/api/lab/detector-series/", body, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(LabSandboxRun.objects.count(), 0)

        run.manifest["purpose"] = "educational_probe"
        run.save(update_fields=["manifest"])
        foreign_user = get_user_model().objects.create_user("foreign-series-owner")
        foreign_user.groups.add(Group.objects.get(name="researcher"))
        self.client.force_authenticate(foreign_user)
        foreign_run = self.client.post(
            "/api/lab/generation/probe/", {"idempotency_key": "foreign-data", "config": {"n": 30}}, format="json"
        ).data["id"]
        self.client.force_authenticate(self.user)
        response = self.client.post(
            "/api/lab/detector-series/", body | {"run_ids": [self.run, foreign_run]}, format="json"
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(LabSandboxRun.objects.count(), 0)

    def test_changed_plan_conflicts_and_invalid_bounds_write_nothing(self):
        from bank.models import LabSandboxRun

        body = {
            "idempotency_key": "fixed",
            "run_ids": [self.run],
            "parameter": "velocity_count_1h",
            "values": [1, 3],
            "basis": "rules",
        }
        first = self.client.post("/api/lab/detector-series/", body, format="json")
        self.assertEqual(first.status_code, 202, first.content)
        self.assertEqual(
            self.client.post("/api/lab/detector-series/", body | {"values": [1, 4]}, format="json").status_code, 409
        )
        self.assertEqual(LabSandboxRun.objects.count(), 2)
        for invalid in (
            body | {"idempotency_key": "too-many-values", "values": [1, 2, 3, 4, 5]},
            body | {"idempotency_key": "duplicate-values", "values": [1, 1]},
            body | {"idempotency_key": "bad-threshold", "parameter": "threshold", "values": [0.2, 0.8]},
            body | {"idempotency_key": "bad-rules", "rules": []},
        ):
            self.assertEqual(self.client.post("/api/lab/detector-series/", invalid, format="json").status_code, 400)
        self.assertEqual(LabSandboxRun.objects.count(), 2)

    def test_series_keeps_failed_variant_with_provenance(self):
        from bank.lab_analysis import canonical_sha256
        from bank.models import LabSandboxRun, ReplayRun

        run = ReplayRun.objects.get(pk=self.run)
        for saved in run.replayresult_set.all():
            saved.assessment["rules"]["rules_version"] = "unknown.rules"
            saved.save(update_fields=["assessment"])
        run.manifest["assessments_sha256"] = canonical_sha256(
            [saved.assessment for saved in run.replayresult_set.order_by("position")]
        )
        run.save(update_fields=["manifest"])
        response = self.client.post(
            "/api/lab/detector-series/",
            {
                "idempotency_key": "failed",
                "run_ids": [self.run],
                "parameter": "amount_threshold_rub",
                "values": [1000, 10000],
                "basis": "rules",
            },
            format="json",
        )
        records = self.completed_records(response)
        self.assertEqual([row["state"] for row in records], ["failed", "failed"])
        self.assertEqual([row["result"] for row in records], [None, None])
        self.assertTrue(all(row["source_sha256"] and row["finished_at"] for row in records))
        self.assertEqual(LabSandboxRun.objects.count(), 2)

    def test_work_budget_is_checked_before_any_variant_is_saved(self):
        from unittest.mock import patch

        from bank.models import LabSandboxRun

        with patch("bank.lab_detector_series.MAX_WORK", 59):
            response = self.client.post(
                "/api/lab/detector-series/",
                {
                    "idempotency_key": "over-budget",
                    "run_ids": [self.run],
                    "parameter": "amount_threshold_rub",
                    "values": [1000, 10000],
                    "basis": "rules",
                },
                format="json",
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(LabSandboxRun.objects.count(), 0)


class DetectorSeriesConcurrencyTests(TransactionTestCase):
    def test_same_key_with_disjoint_sources_accepts_exactly_one_plan(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from django.db import close_old_connections, connections

        user = get_user_model().objects.create_user("concurrent-series-owner")
        user.groups.add(Group.objects.create(name="researcher"))
        client = APIClient()
        client.force_authenticate(user)
        runs = []
        for index in range(2):
            response = client.post(
                "/api/lab/generation/probe/",
                {"idempotency_key": f"source-{index}", "config": {"n": 30, "seed": 42 + index}},
                format="json",
            )
            self.assertEqual(response.status_code, 201, response.content)
            runs.append(response.data["id"])
        start = Barrier(2)

        def request_series(run_id):
            close_old_connections()
            try:
                worker = APIClient()
                worker.force_authenticate(get_user_model().objects.get(pk=user.pk))
                start.wait(timeout=10)
                response = worker.post(
                    "/api/lab/detector-series/",
                    {
                        "idempotency_key": "shared-key",
                        "run_ids": [run_id],
                        "parameter": "amount_threshold_rub",
                        "values": [1000, 10000, 20000, 30000],
                        "basis": "rules",
                    },
                    format="json",
                )
                return response.status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(request_series, runs))
        self.assertEqual(sorted(statuses), [202, 409])
        history = client.get("/api/lab/detector-series/").data
        self.assertEqual(history["total"], 4)
        self.assertEqual(len({tuple(row["config"]["series_plan"]["run_ids"]) for row in history["records"]}), 1)
