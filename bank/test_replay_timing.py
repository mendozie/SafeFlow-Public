from datetime import UTC, datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from bank.models import ReplayRun
from bank.replay_service import replay_step
from bank.tasks import replay_task


class ReplayTimingTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("timing-researcher")
        self.user.groups.add(Group.objects.create(name="researcher"))
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def create_run(self, key="timing"):
        return self.client.post(
            "/api/lab/runs/",
            {
                "idempotency_key": key,
                "n": 2,
                "seed": 42,
                "fraud_ratio": "0.1",
                "duration_days": 3,
                "clients": 3,
                "mode": "analytical",
                "pace_per_second": 10,
                "artifact_id": None,
            },
            format="json",
        ).data

    def test_real_timestamps_follow_queue_start_completion_without_polling_changes(self):
        queued_at = datetime(2026, 9, 17, 9, 0, tzinfo=UTC)
        started_at = datetime(2026, 9, 17, 9, 1, tzinfo=UTC)
        finished_at = datetime(2026, 9, 17, 9, 2, tzinfo=UTC)
        with patch("django.utils.timezone.now", return_value=queued_at):
            queued = self.create_run()
        self.assertEqual(queued["created_at"], queued_at)
        self.assertIsNone(queued["started_at"])
        self.assertIsNone(queued["finished_at"])
        with patch("django.utils.timezone.now", return_value=started_at):
            replay_step(queued["id"], schedule=False)
        with patch("django.utils.timezone.now", return_value=finished_at):
            replay_step(queued["id"], schedule=False)
        final = self.client.get(f"/api/lab/runs/{queued['id']}/").data
        self.assertEqual(final["started_at"], started_at)
        self.assertEqual(final["finished_at"], finished_at)
        self.assertEqual(final["updated_at"], finished_at)
        replay_step(queued["id"], schedule=False)
        self.assertEqual(self.client.get(f"/api/lab/runs/{queued['id']}/").data["finished_at"], finished_at)

    def test_failure_and_explicit_retry_preserve_first_start_and_reset_end(self):
        data = self.create_run("retry-clock")
        run = ReplayRun.objects.get(pk=data["id"])
        run.config["artifact_id"] = "unavailable"
        run.save()
        started_at = datetime(2026, 9, 17, 10, 0, tzinfo=UTC)
        with patch("django.utils.timezone.now", return_value=started_at):
            with self.assertRaises(ValueError):
                replay_task(str(run.pk))
        failed = self.client.get(f"/api/lab/runs/{run.pk}/").data
        self.assertEqual(failed["started_at"], started_at)
        self.assertEqual(failed["finished_at"], started_at)
        self.assertEqual(failed["updated_at"], started_at)
        replay_task(str(run.pk))
        resumed = self.client.post(f"/api/lab/runs/{run.pk}/resume/", {}, format="json").data
        self.assertEqual(resumed["started_at"], started_at)
        self.assertIsNone(resumed["finished_at"])
        self.assertEqual(resumed["state"], "queued")
        replay_step(run.pk, schedule=False, generation=0)
        self.assertEqual(self.client.get(f"/api/lab/runs/{run.pk}/").data["state"], "queued")

    def test_cancel_before_start_has_end_but_no_start_and_repeated_cancel_is_stable(self):
        data = self.create_run("cancel-clock")
        end = datetime(2026, 9, 17, 11, 0, tzinfo=UTC)
        with patch("django.utils.timezone.now", return_value=end):
            cancelled = self.client.post(f"/api/lab/runs/{data['id']}/cancel/", {}, format="json").data
        self.assertIsNone(cancelled["started_at"])
        self.assertEqual(cancelled["finished_at"], end)
        repeated = self.client.post(f"/api/lab/runs/{data['id']}/cancel/", {}, format="json").data
        self.assertEqual(repeated["finished_at"], end)
        self.assertEqual(repeated["updated_at"], end)

    def test_historical_unknown_times_are_not_inferred_from_updated_at(self):
        run = ReplayRun.objects.create(
            owner=self.user, idempotency_key="legacy", config={}, state="succeeded", created_at=None
        )
        data = self.client.get("/api/lab/runs/").data[0]
        self.assertEqual(data["id"], str(run.pk))
        self.assertIsNone(data["created_at"])
        self.assertIsNone(data["started_at"])
        self.assertIsNone(data["finished_at"])

    def test_pause_and_lost_worker_do_not_invent_completion(self):
        from procrastinate.contrib.django.models import ProcrastinateJob

        data = self.create_run("interrupt-clock")
        job = ProcrastinateJob.objects.get(task_name="bank.replay", args__run_id=data["id"])
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute("UPDATE procrastinate_jobs SET status = %s WHERE id = %s", ["doing", job.pk])
        interrupted = self.client.get(f"/api/lab/runs/{data['id']}/").data
        self.assertEqual(interrupted["state"], "interrupted")
        self.assertIsNone(interrupted["started_at"])
        self.assertIsNone(interrupted["finished_at"])
        resumed = self.client.post(f"/api/lab/runs/{data['id']}/resume/", {}, format="json").data
        self.assertEqual(resumed["state"], "queued")
        replay_step(data["id"], schedule=False, generation=1)
        paused = self.client.post(f"/api/lab/runs/{data['id']}/pause/", {}, format="json").data
        self.assertIsNotNone(paused["started_at"])
        self.assertIsNone(paused["finished_at"])
        self.assertEqual(paused["position"], 1)


class ReplayReadTimingTests(TransactionTestCase):
    def test_run_details_remain_readable_while_worker_holds_progress_lock(self):
        import threading

        from django.db import close_old_connections, connection, transaction

        user = get_user_model().objects.create_user("timing-read")
        user.groups.add(Group.objects.create(name="researcher"))
        run = ReplayRun.objects.create(owner=user, idempotency_key="read", config={}, state="running", total=2)
        client = APIClient()
        client.force_authenticate(user)
        locked, release = threading.Event(), threading.Event()

        def worker_transaction():
            close_old_connections()
            try:
                with transaction.atomic():
                    ReplayRun.objects.select_for_update().get(pk=run.pk)
                    locked.set()
                    release.wait(5)
            finally:
                close_old_connections()

        thread = threading.Thread(target=worker_transaction)
        thread.start()
        try:
            self.assertTrue(locked.wait(3))
            with connection.cursor() as cursor:
                cursor.execute("SET statement_timeout = '200ms'")
            response = client.get(f"/api/lab/runs/{run.pk}/")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data["state"], "running")
        finally:
            release.set()
            thread.join(5)
            with connection.cursor() as cursor:
                cursor.execute("SET statement_timeout = 0")
