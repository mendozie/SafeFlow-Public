import platform

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from bank.models import ReplayRun


class LabGenerationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("generation-researcher")
        self.user.groups.add(Group.objects.create(name="researcher"))
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_probe_is_bounded_saved_and_idempotent_with_actual_scenario(self):
        body = {
            "idempotency_key": "probe-1",
            "config": {
                "n": 101,
                "seed": 44,
                "fraud_ratio": "0.1",
                "duration_days": 3,
                "clients": 6,
                "fraud_scenario": "ato",
            },
        }
        response = self.client.post("/api/lab/generation/probe/", body, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        run = ReplayRun.objects.get(pk=response.data["id"])
        self.assertEqual(run.state, "succeeded")
        self.assertEqual(run.manifest["purpose"], "educational_probe")
        self.assertEqual(run.replayresult_set.count(), 101)
        self.assertEqual(len(run.manifest["truth_sha256"]), 64)
        self.assertEqual(len(run.manifest["assessments_sha256"]), 64)
        self.assertEqual(run.manifest["python"], platform.python_version())
        self.assertIn("Django", run.manifest["packages"])
        passport = self.client.get(f"/api/lab/runs/{run.pk}/passport/")
        self.assertEqual(passport.data["checks"]["hash_scope"], "events_truth_assessments")
        self.assertEqual(passport.data["checks"]["hash_status"], "verified")
        variant = self.client.post(
            f"/api/lab/runs/{run.pk}/sandbox/",
            {"idempotency_key": "config-evidence", "basis": "rules", "rules": {"amount_threshold_rub": 10000}},
            format="json",
        )
        self.assertEqual(variant.status_code, 202, variant.content)
        from bank.lab_sandbox_service import execute_sandbox

        execute_sandbox(variant.data["id"])
        variant = self.client.get(f"/api/lab/sandbox/{variant.data['id']}/")
        self.assertEqual(variant.status_code, 200, variant.content)
        self.assertEqual(variant.data["result"]["source_config"]["rules"]["amount_threshold_rub"], 5000)
        self.assertEqual(variant.data["result"]["variant_config"]["rules"]["amount_threshold_rub"], 10000)
        fraud = [row for row in run.replaytruth.rows if row["is_fraud"]]
        self.assertEqual(len(fraud), 10)
        self.assertEqual({row["scenario"] for row in fraud}, {"ato"})
        repeated = self.client.post("/api/lab/generation/probe/", body, format="json")
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.data["id"], str(run.pk))
        self.assertEqual(ReplayRun.objects.count(), 1)
        invalid = body | {"idempotency_key": "too-big", "config": body["config"] | {"n": 501}}
        self.assertEqual(self.client.post("/api/lab/generation/probe/", invalid, format="json").status_code, 400)

    def test_new_generation_detects_aligned_truth_and_assessment_changes(self):
        from bank.models import ReplayResult

        first = self.client.post(
            "/api/lab/generation/probe/", {"idempotency_key": "truth-integrity", "config": {"n": 12}}, format="json"
        )
        run = ReplayRun.objects.get(pk=first.data["id"])
        truth = run.replaytruth
        truth.rows[0]["is_fraud"] = not truth.rows[0]["is_fraud"]
        truth.save(update_fields=["rows"])
        self.assertEqual(self.client.get(f"/api/lab/runs/{run.pk}/passport/").status_code, 409)

        second = self.client.post(
            "/api/lab/generation/probe/",
            {"idempotency_key": "assessment-integrity", "config": {"n": 12}},
            format="json",
        )
        run = ReplayRun.objects.get(pk=second.data["id"])
        assessment = ReplayResult.objects.filter(run=run).order_by("position").first()
        assessment.assessment["rules"]["flagged"] = not assessment.assessment["rules"]["flagged"]
        assessment.save(update_fields=["assessment"])
        self.assertEqual(self.client.get(f"/api/lab/runs/{run.pk}/passport/").status_code, 409)

    def test_saved_presets_are_owner_scoped_and_validate_before_saving(self):
        body = {"name": "Только захват аккаунта", "config": {"fraud_scenario": "ato", "n": 200}}
        saved = self.client.post("/api/lab/generation/presets/", body, format="json")
        self.assertEqual(saved.status_code, 201, saved.content)
        listing = self.client.get("/api/lab/generation/presets/").data
        self.assertEqual(listing["saved"][0]["config"]["fraud_scenario"], "ato")
        self.assertEqual(len(listing["builtins"]), 3)
        self.client.force_authenticate(get_user_model().objects.create_user("no-research"))
        self.assertEqual(self.client.get("/api/lab/generation/presets/").status_code, 403)

    def test_mixture_is_saved_with_its_own_version_and_exact_attempt_denominator(self):
        body = {
            "idempotency_key": "mixture",
            "config": {"n": 101, "fraud_ratio": "0.1", "fraud_scenario": "mixed", "ato_fraction": "0.25"},
        }
        response = self.client.post("/api/lab/generation/probe/", body, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        run = ReplayRun.objects.get(pk=response.data["id"])
        self.assertEqual(run.manifest["generator"], "generator.v2-mixture")
        self.assertEqual(run.config["ato_fraction"], "0.25")
        self.assertEqual(sum(row["scenario"] == "ato" for row in run.replaytruth.rows), 3)
        self.assertEqual(sum(row["scenario"] == "social_engineering" for row in run.replaytruth.rows), 7)
        invalid = body | {"idempotency_key": "wrong", "config": body["config"] | {"fraud_scenario": "ato"}}
        self.assertEqual(self.client.post("/api/lab/generation/probe/", invalid, format="json").status_code, 400)

    def test_series_rejects_unbounded_plan_and_records_predeclared_runs(self):
        body = {
            "idempotency_key": "series-1",
            "config": {"n": 10},
            "parameter": "fraud_ratio",
            "values": ["0.01", "0.1"],
            "seeds": [61, 62],
        }
        result = self.client.post("/api/lab/generation/series/", body, format="json")
        self.assertEqual(result.status_code, 201, result.content)
        self.assertEqual(len(result.data["runs"]), 4)
        self.assertEqual({row["config"]["seed"] for row in result.data["runs"]}, {61, 62})
        again = self.client.post("/api/lab/generation/series/", body, format="json")
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual([row["id"] for row in result.data["runs"]], [row["id"] for row in again.data["runs"]])
        invalid = body | {"idempotency_key": "huge", "values": ["0.01"] * 9}
        self.assertEqual(self.client.post("/api/lab/generation/series/", invalid, format="json").status_code, 400)

    def test_full_generation_uses_durable_worker_and_repeat_does_not_duplicate(self):
        from bank.replay_service import replay_step

        response = self.client.post(
            "/api/lab/generation/runs/",
            {
                "idempotency_key": "full-1",
                "config": {"n": 20, "fraud_ratio": "0.1", "fraud_scenario": "social_engineering"},
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.data["state"], "queued")
        run_id = response.data["id"]
        replay_step(run_id, schedule=False, generation=0, position=0)
        replay_step(run_id, schedule=False, generation=0, position=0)
        run = ReplayRun.objects.get(pk=run_id)
        self.assertEqual(run.state, "succeeded")
        self.assertEqual(run.replayresult_set.count(), 20)
        self.assertEqual(run.manifest["purpose"], "educational")

    def test_cancelled_batch_job_cannot_publish_and_resume_keeps_first_start(self):
        from datetime import timedelta

        from django.utils import timezone

        from bank.replay_service import replay_step

        response = self.client.post(
            "/api/lab/generation/runs/", {"idempotency_key": "pause-batch", "config": {"n": 5}}, format="json"
        )
        run_id = response.data["id"]
        first_start = timezone.now() - timedelta(minutes=1)
        ReplayRun.objects.filter(pk=run_id).update(started_at=first_start)
        self.assertEqual(self.client.post(f"/api/lab/runs/{run_id}/pause/").status_code, 200)
        replay_step(run_id, schedule=False, generation=0, position=0)
        self.assertEqual(ReplayRun.objects.get(pk=run_id).replayresult_set.count(), 0)
        self.assertEqual(self.client.post(f"/api/lab/runs/{run_id}/resume/").status_code, 200)
        replay_step(run_id, schedule=False, generation=2, position=0)
        run = ReplayRun.objects.get(pk=run_id)
        self.assertEqual(run.state, "succeeded")
        self.assertEqual(run.started_at, first_start)


class BatchGenerationCancellationTests(TransactionTestCase):
    def _interrupt_during_generation(self, action):
        import threading
        from concurrent.futures import ThreadPoolExecutor, TimeoutError
        from unittest.mock import patch

        from django.db import close_old_connections

        from bank.replay_service import replay_step
        from safeflow.generator import generate

        user = get_user_model().objects.create_user(f"generation-{action}-owner")
        user.groups.add(Group.objects.create(name="researcher"))
        run = ReplayRun.objects.create(
            owner=user,
            idempotency_key=f"{action}-computing",
            total=10,
            config={
                "n": 10,
                "seed": 42,
                "fraud_ratio": "0.1",
                "duration_days": 3,
                "clients": 3,
                "fraud_scenario": "mixed",
                "mode": "analytical",
                "pace_per_second": 100,
                "artifact_id": None,
                "purpose": "educational",
                "batch_generation": True,
            },
        )
        entered, release = threading.Event(), threading.Event()
        failures = []

        def slow_generate(*args, **kwargs):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("generation_test_release_missing")
            return generate(*args, **kwargs)

        def worker():
            close_old_connections()
            try:
                replay_step(run.pk, schedule=False, generation=0, position=0)
            except Exception as exc:
                failures.append(exc)
            finally:
                close_old_connections()

        def interrupt():
            close_old_connections()
            try:
                client = APIClient()
                client.force_authenticate(user)
                return client.post(f"/api/lab/runs/{run.pk}/{action}/", {}, format="json")
            finally:
                close_old_connections()

        with patch("safeflow.generator.generate", side_effect=slow_generate):
            thread = threading.Thread(target=worker)
            thread.start()
            try:
                self.assertTrue(entered.wait(3))
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(interrupt)
                    try:
                        response = future.result(timeout=1.5)
                        interrupted_while_computing = True
                    except TimeoutError:
                        interrupted_while_computing = False
                        response = None
                    finally:
                        release.set()
            finally:
                release.set()
                thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertFalse(failures)
        self.assertTrue(interrupted_while_computing, f"{action} waited for generation transaction")
        self.assertEqual(response.status_code, 200, response.content)
        run.refresh_from_db()
        self.assertEqual(run.state, "cancelled" if action == "cancel" else "paused")
        self.assertEqual(run.position, 0)
        self.assertEqual(run.events, [])
        self.assertEqual(run.manifest, {})
        self.assertFalse(hasattr(run, "replaytruth"))
        self.assertEqual(run.replayresult_set.count(), 0)
        return run, user

    def test_cancel_during_generation_returns_before_compute_and_discards_stale_result(self):
        self._interrupt_during_generation("cancel")

    def test_pause_during_generation_disallows_stale_publish_and_resume_succeeds(self):
        from bank.replay_service import replay_step

        run, user = self._interrupt_during_generation("pause")
        started_at = run.started_at
        client = APIClient()
        client.force_authenticate(user)
        self.assertEqual(client.post(f"/api/lab/runs/{run.pk}/resume/", {}, format="json").status_code, 200)
        replay_step(run.pk, schedule=False, generation=2, position=0)
        run.refresh_from_db()
        self.assertEqual(run.state, "succeeded")
        self.assertEqual(run.position, 10)
        self.assertEqual(run.replayresult_set.count(), 10)
        self.assertEqual(run.started_at, started_at)

    def test_concurrent_workers_publish_one_snapshot(self):
        import threading
        from unittest.mock import patch

        from django.db import close_old_connections

        from bank.replay_service import replay_step
        from safeflow.generator import generate

        user = get_user_model().objects.create_user("generation-race-owner")
        run = ReplayRun.objects.create(
            owner=user,
            idempotency_key="same-generation-race",
            total=10,
            config={
                "n": 10,
                "seed": 42,
                "fraud_ratio": "0.1",
                "duration_days": 3,
                "clients": 3,
                "fraud_scenario": "mixed",
                "mode": "analytical",
                "pace_per_second": 100,
                "artifact_id": None,
                "purpose": "educational",
                "batch_generation": True,
            },
        )
        entered, release = threading.Event(), threading.Event()
        gate = threading.Lock()
        count = [0]
        failures = []

        def slow_generate(*args, **kwargs):
            with gate:
                count[0] += 1
                if count[0] == 2:
                    entered.set()
            if not release.wait(5):
                raise TimeoutError("generation_test_release_missing")
            return generate(*args, **kwargs)

        def worker():
            close_old_connections()
            try:
                replay_step(run.pk, schedule=False, generation=0, position=0)
            except Exception as exc:
                failures.append(exc)
            finally:
                close_old_connections()

        with patch("safeflow.generator.generate", side_effect=slow_generate):
            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            try:
                self.assertTrue(entered.wait(3), "second worker blocked on generation transaction")
            finally:
                release.set()
                for thread in threads:
                    thread.join(5)
        self.assertFalse(failures)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        run.refresh_from_db()
        self.assertEqual(run.state, "succeeded")
        self.assertEqual(run.position, 10)
        self.assertEqual(run.replayresult_set.count(), 10)
        self.assertEqual(len(run.replaytruth.rows), 10)
